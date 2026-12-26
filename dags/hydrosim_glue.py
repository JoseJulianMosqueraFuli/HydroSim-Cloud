"""Manual replay of one batch on an existing Glue job. Target: Airflow 3 on MWAA."""
from __future__ import annotations

import json
from uuid import uuid4

from airflow.sdk import DAG, Param, PokeReturnValue, get_current_context, task


@task(retries=0)
def start_glue():
    import boto3
    from botocore.config import Config

    params = get_current_context()["params"]
    # StartJobRun has no client token. Avoid blind retries after a lost response.
    glue = boto3.client("glue", config=Config(retries={"total_max_attempts": 1}))
    job = glue.get_job(JobName=params["job_name"])["Job"]
    if job["NonOverridableArguments"]["--bucket"] != params["bucket"]:
        raise ValueError("Bucket does not match the configured Glue job.")
    request_id = uuid4().hex
    run = glue.start_job_run(
        JobName=params["job_name"],
        Arguments={"--batch_id": params["batch_id"], "--request_id": request_id},
    )
    return {"glue_id": run["JobRunId"], "request_id": request_id}


@task.sensor(mode="reschedule", poke_interval=60, timeout=1800, retries=0)
def wait_for_glue(attempt):
    import boto3

    params = get_current_context()["params"]
    run = boto3.client("glue").get_job_run(JobName=params["job_name"], RunId=attempt["glue_id"])
    state = run["JobRun"]["JobRunState"]
    if state in {"STARTING", "RUNNING", "WAITING", "STOPPING"}:
        return PokeReturnValue(is_done=False)
    if state != "SUCCEEDED":
        raise RuntimeError(f"Glue run {attempt['glue_id']} ended with {state}")
    return PokeReturnValue(is_done=True, xcom_value=attempt["request_id"])


@task(retries=0)
def verify_output(request_id):
    import boto3

    params = get_current_context()["params"]
    key = f"analytics/reports/{params['batch_id']}.json"
    response = boto3.client("s3").get_object(Bucket=params["bucket"], Key=key)
    with response["Body"] as stream:
        report = json.loads(stream.read(8192))
    if report["batch_id"] != params["batch_id"] or report["run_id"] != request_id:
        raise ValueError("Stale batch report.")
    if not report["gold_rows"] or report["gold_sha256"] != params["gold_sha256"]:
        raise ValueError("Empty gold or digest differs from local reference.")
    rows = report["silver_rows"] + report["duplicate_rows"] + report["rejected_rows"]
    if rows != report["input_rows"]:
        raise ValueError("Input count does not reconcile.")
    return key


with DAG(
    dag_id="hydrosim_glue",
    schedule=None,
    catchup=False,
    max_active_runs=1,
    params={
        "batch_id": Param(type="string", pattern="^[0-9a-f]{64}$", maxLength=64),
        "gold_sha256": Param(type="string", pattern="^[0-9a-f]{64}$", maxLength=64),
        "bucket": Param(type="string", pattern="^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$"),
        "job_name": Param(type="string", pattern="^[a-zA-Z0-9-]{1,128}$"),
    },
) as dag:
    verify_output(wait_for_glue(start_glue()))
