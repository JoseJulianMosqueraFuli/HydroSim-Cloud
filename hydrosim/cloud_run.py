"""Reproduce an existing Glue batch directly or via an existing MWAA Serverless workflow."""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import time
from contextlib import closing
from pathlib import Path
from typing import Any
from uuid import uuid4

from hydrosim.analytics import read_input, transform
from hydrosim.lab import compare

GLUE_DONE = {"SUCCEEDED", "STOPPED", "FAILED", "TIMEOUT", "ERROR", "EXPIRED"}


def _items(call, field, **params):
    # Both APIs return NextToken. Never infer "absent" from just the first page.
    seen = set()
    while True:
        page = call(**params)
        yield from page[field]
        token = page.get("NextToken")
        if not token:
            return
        if token in seen or len(seen) >= 100:
            raise RuntimeError("No se pudo verificar el inventario completo.")
        seen.add(token)
        params["NextToken"] = token


def _download(s3, target, key, **kwargs):
    response = s3.get_object(**target, Key=key, **kwargs)
    with closing(response["Body"]) as stream:
        data = stream.read(8193)
    if len(data) > 8192 or len(data) != response["ContentLength"]:
        raise ValueError("Informe o definición de S3 incompleto o demasiado grande.")
    return data


def _workflow(client, s3, target, args, batch_id):
    from workflows.serverless import render

    service = client("mwaa-serverless")
    workflow = service.get_workflow(WorkflowArn=args.workflow_arn, WorkflowVersion=args.workflow_version)
    location = workflow["DefinitionS3Location"]
    if (workflow["WorkflowStatus"] != "READY" or workflow["WorkflowVersion"] != args.workflow_version
            or workflow.get("Code") or workflow.get("Environment", {}).get("Variables")
            or workflow.get("ScheduleConfiguration", {}).get("CronExpression")
            or location["Bucket"] != args.bucket or location.get("VersionId") in (None, "", "null")
            or not location["ObjectKey"].startswith("labs/serverless/")):
        raise ValueError("Se requiere el flujo manual de laboratorio con YAML versionado.")
    yaml = _download(s3, target, location["ObjectKey"], VersionId=location["VersionId"])
    if yaml != render(args.job_name, batch_id, args.request_id).encode():
        raise ValueError("La definición del flujo difiere del job, lote o intento solicitado.")
    if service.list_workflow_runs(WorkflowArn=args.workflow_arn, MaxResults=1)["WorkflowRuns"]:
        raise ValueError("El flujo ya tuvo una ejecución. Revisa su historial antes de repetir.")
    names = _items(client("mwaa").list_environments, "Environments")
    project = args.job_name.removesuffix("-telemetry-dev")
    if any(name == args.small_name or name.startswith(f"{project}-small-") for name in names):
        raise ValueError("El entorno Small aún existe.")
    return service


def _wait(fetch, state, success, timeout):
    deadline = time.monotonic() + timeout
    while True:
        record = fetch()
        status = record[state]
        if status == success:
            return record
        if status not in {"STARTING", "RUNNING", "WAITING", "QUEUED", "STOPPING"}:
            raise RuntimeError(f"Ejecución terminada sin éxito ({status}).")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Espera agotada. El trabajo remoto puede seguir activo.")
        time.sleep(min(15, remaining))


def _execute(client, args, data, batch_id, previous, receipt):
    if client("sts").get_caller_identity()["Account"] != args.expected_owner:
        raise ValueError("La cuenta AWS activa no coincide con la esperada.")
    target = {"Bucket": args.bucket, "ExpectedBucketOwner": args.expected_owner}
    s3, glue = client("s3"), client("glue")
    head = s3.head_object(**target, Key=f"analytics/raw/{batch_id}/events.jsonl", ChecksumMode="ENABLED")
    checksum = base64.b64encode(bytes.fromhex(batch_id)).decode()
    if head.get("ChecksumSHA256") != checksum or head["ContentLength"] != len(data):
        raise ValueError("Los bytes del origen en S3 no coinciden con el lote local.")
    job = glue.get_job(JobName=args.job_name)["Job"]
    if (job["NonOverridableArguments"].get("--bucket") != args.bucket
            or job["Command"]["ScriptLocation"] != f"s3://{args.bucket}/analytics/jobs/telemetry.py"
            or job["ExecutionProperty"]["MaxConcurrentRuns"] != 1 or job["MaxRetries"] != 0
            or job["Timeout"] > 15 or job["NumberOfWorkers"] != 2 or job["WorkerType"] != "G.1X"):
        raise ValueError("El destino o los límites del job no coinciden con dev.")

    workflow = _workflow(client, s3, target, args, batch_id) if args.route == "serverless" else None
    for job_run in _items(glue.get_job_runs, "JobRuns", JobName=args.job_name):
        if job_run["JobRunState"] not in GLUE_DONE:
            raise ValueError("Hay otra ejecución de Glue pendiente.")
        if job_run.get("Arguments", {}).get("--request_id") == args.request_id:
            raise ValueError("El identificador de intento ya se usó.")

    # Keep the correlation ID even if AWS accepted the start but the response was lost.
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with open(receipt, "x", encoding="utf-8", opener=_private_file) as log:
        print(json.dumps({"request_id": args.request_id, "batch_id": batch_id,
                          "route": args.route, "job": args.job_name}), file=log, flush=True)
        if workflow:
            started = workflow.start_workflow_run(
                WorkflowArn=args.workflow_arn, WorkflowVersion=args.workflow_version,
                ClientToken=f"start-{args.request_id}",
            )
            remote_id = started["RunId"]
        else:
            started = glue.start_job_run(JobName=args.job_name, Arguments={
                "--batch_id": batch_id, "--request_id": args.request_id,
            })
            remote_id = started["JobRunId"]
        print(json.dumps({"remote_id": remote_id}), file=log)

    if workflow:
        _wait(lambda: workflow.get_workflow_run(
            WorkflowArn=args.workflow_arn, RunId=remote_id,
        )["RunDetail"], "RunState", "SUCCESS", args.timeout)
        matches = [r for r in _items(glue.get_job_runs, "JobRuns", JobName=args.job_name)
                   if r.get("Arguments", {}).get("--request_id") == args.request_id]
        if len(matches) != 1:
            raise ValueError("Se esperaba exactamente un job de Glue para este intento.")
        completed = matches[0]
    else:
        completed = _wait(lambda: glue.get_job_run(
            JobName=args.job_name, RunId=remote_id,
        )["JobRun"], "JobRunState", "SUCCEEDED", args.timeout)

    if (completed["JobRunState"] != "SUCCEEDED"
            or completed["Arguments"].get("--batch_id") != batch_id
            or completed["Arguments"].get("--request_id") != args.request_id):
        raise ValueError("Glue no confirmó el intento y lote previstos.")
    raw = _download(s3, target, f"analytics/reports/{batch_id}.json")
    result = compare(data, json.loads(raw), expected_run_id=args.request_id, previous=previous)
    with open(args.output, "xb", opener=_private_file) as output:
        output.write(raw)
    return {**result, "glue_run_id": completed["Id"], "remote_id": remote_id}


def _private_file(path, flags):
    return os.open(path, flags, 0o600)


def _dispatch(args, data, batch_id, previous, receipt):
    try:
        import boto3
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        raise RuntimeError("Instala el extra aws con boto3 actualizado.") from None

    # StartJobRun lacks an idempotency token. Never let the SDK replay a lost start.
    config = Config(connect_timeout=5, read_timeout=20, retries={"total_max_attempts": 1})

    def client(service):
        return boto3.client(service, region_name=args.region, config=config)

    try:
        return _execute(client, args, data, batch_id, previous, receipt)
    except (BotoCoreError, ClientError, KeyError) as exc:
        raise RuntimeError(f"Respuesta AWS inválida o fallida ({type(exc).__name__}).") from None


def run(args: argparse.Namespace) -> dict[str, Any]:
    if not (re.fullmatch("[0-9]{12}", args.expected_owner)
            and re.fullmatch("[a-z]{2}-[a-z]+-[0-9]+", args.region)
            and re.fullmatch("[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", args.bucket)
            and re.fullmatch("[a-zA-Z0-9-]{1,128}", args.job_name)
            and 1 <= args.timeout <= 1800):
        raise ValueError("Verifica cuenta, bucket, job y tiempo de espera (1–1800 segundos).")
    receipt = args.output.with_name(args.output.name + ".attempt.jsonl")
    if args.output.exists() or receipt.exists():
        raise ValueError("Ya hay evidencia en esa ruta. Revisa el intento existente.")
    data = read_input(args.input)
    expected = transform(data).report()
    if not expected["gold_rows"]:
        raise ValueError("No hay agregados válidos que conciliar.")
    previous = None
    if args.route == "serverless":
        prefix = f"arn:aws:airflow-serverless:{args.region}:{args.expected_owner}:workflow/"
        if not (re.fullmatch(re.escape(prefix) + r"[a-zA-Z0-9][a-zA-Z0-9._-]*-[a-zA-Z0-9]{10}", args.workflow_arn)
                and re.fullmatch("[a-z0-9]{32}", args.workflow_version)
                and re.fullmatch("[0-9a-f]{32}", args.request_id)
                and re.fullmatch("[a-zA-Z0-9-]+-small-[a-zA-Z0-9-]+", args.small_name)):
            raise ValueError("Verifica ARN, versión, entorno Small e identificador del intento.")
        previous = json.loads(read_input(args.previous_report))
        compare(data, previous)
        prior_id = previous.get("run_id")
        if not isinstance(prior_id, str) or not prior_id.strip() or prior_id == args.request_id:
            raise ValueError("Se necesita un intento distinto del informe de Small.")
    else:
        args.request_id = uuid4().hex

    plan = {"route": args.route, "job": args.job_name, "bucket": args.bucket,
            "region": args.region, "output": str(args.output), "attempt_log": str(receipt),
            "request_id": args.request_id, "dry_run": not args.execute}
    if not args.execute:
        return {**plan, "expected": expected}
    result = _dispatch(args, data, expected["batch_id"], previous, receipt)
    return {**plan, **result}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="route", required=True)
    glue = commands.add_parser("glue", allow_abbrev=False)
    serverless = commands.add_parser("serverless", allow_abbrev=False)
    for command in (glue, serverless):
        command.add_argument("--input", type=Path, required=True)
        command.add_argument("--output", type=Path, required=True)
        command.add_argument("--bucket", required=True)
        command.add_argument("--expected-owner", required=True)
        command.add_argument("--job-name", required=True)
        command.add_argument("--region", default="us-east-1")
        command.add_argument("--timeout", type=int, default=1500)
        command.add_argument("--execute", action="store_true", help="Iniciar la ejecución facturable.")
    serverless.add_argument("--workflow-arn", required=True)
    serverless.add_argument("--workflow-version", required=True)
    serverless.add_argument("--request-id", required=True)
    serverless.add_argument("--small-name", required=True)
    serverless.add_argument("--previous-report", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(run(args), indent=2))
    except (OSError, ValueError, RuntimeError, RecursionError) as error:
        parser.error(f"{error} Si se creó {args.output}.attempt.jsonl, revisa AWS antes de repetir.")


if __name__ == "__main__":
    main()
