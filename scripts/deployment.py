"""Run only the two reviewed Terraform roots, without publishing plans or state."""

import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

ROOTS = Path(__file__).resolve().parents[1] / "infra" / "environments"
PROJECT = "hydrosim-cloud"
GLUE_JOB = f"{PROJECT}-telemetry-dev"
DEV_RUNTIME = {
    "aws_apigatewayv2_api.http[0]", "aws_apigatewayv2_integration.api_lambda[0]",
    "aws_apigatewayv2_route.api[0]", "aws_apigatewayv2_stage.default[0]",
    "aws_lambda_function.api[0]", "aws_lambda_function.worker[0]",
    "aws_lambda_permission.api_gateway[0]", "aws_sfn_state_machine.scenarios[0]",
    "aws_cloudwatch_log_group.api[0]", "aws_cloudwatch_log_group.worker[0]",
    'aws_cloudwatch_log_group.glue["error"]', 'aws_cloudwatch_log_group.glue["output"]',
    'aws_s3_object.glue["telemetry.py"]', 'aws_s3_object.glue["contract.zip"]',
    "aws_glue_job.telemetry[0]",
} | {
    f"aws_iam_{kind}.{name}[0]"
    for kind in ("role", "role_policy")
    for name in ("api_lambda", "worker_lambda", "step_functions", "glue")
}
MWAA_RUNTIME = {
    "aws_mwaa_environment.small[0]", "aws_s3_object.dag[0]",
    "aws_iam_role.execution[0]", "aws_iam_role_policy.execution[0]",
    'aws_cloudwatch_log_group.mwaa["DAGProcessing"]', 'aws_cloudwatch_log_group.mwaa["Task"]',
}


class Blocked(Exception):
    """Messages must be safe for public logs."""


def require(condition, message):
    if not condition:
        raise Blocked(message)


@dataclass(frozen=True)
class Request:
    target: str
    operation: str
    account: str
    region: str
    variables: dict

    @property
    def bucket(self):
        return f"{PROJECT}-tfstate-{self.account}-{self.region}"

    @property
    def small_name(self):
        return f"{PROJECT}-small-{self.variables['lab']['window_id']}"


def request(env):
    target, operation = env.get("TARGET"), env.get("OPERATION")
    require(target in ("dev", "mwaa-lab"), "Destino desconocido.")
    require(operation in ("plan", "apply", "destroy"), "Operación desconocida.")
    destroy = operation == "destroy"
    expected = f"destroy {target}" if destroy else ""
    require(env.get("CONFIRMATION", "") == expected, "Verifica la confirmación de retirada.")
    account, region = env.get("AWS_ACCOUNT_ID", ""), env.get("AWS_REGION", "")
    require(re.fullmatch("[0-9]{12}", account), "Configura el secreto AWS_ACCOUNT_ID.")
    require(re.fullmatch("[a-z]{2}-[a-z]+-[0-9]+", region), "Revisa AWS_REGION.")
    glue, window = env.get("ENABLE_GLUE", "false"), env.get("WINDOW_ID", "")
    require(glue in ("true", "false") and (glue == "false" or (target == "dev" and not destroy)),
            "Activa Glue solo con plan o apply de dev.")
    if target == "dev":
        require(not window, "Solo MWAA admite window_id.")
        tags = json.loads(env.get("DEV_TAGS") or "{}")
        require(isinstance(tags, dict) and all(isinstance(v, str) for v in tags.values()),
                "DEV_TAGS debe ser un objeto JSON de cadenas.")
        limit = env.get("BUDGET_LIMIT_USD") or "200"
        require(re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", limit) and float(limit) > 0,
                "Revisa BUDGET_LIMIT_USD.")
        variables = dict(aws_region=region, runtime_enabled=not destroy, tags=tags,
                         enable_analytics_glue=glue == "true", monthly_budget_usd=limit,
                         budget_email=env.get("BUDGET_EMAIL") or None)
    else:
        require(re.fullmatch("[a-z0-9][a-z0-9-]{0,15}", window), "Revisa window_id de MWAA.")
        subnets = json.loads(env.get("MWAA_SUBNET_IDS") or "[]")
        group = env.get("MWAA_SECURITY_GROUP_ID", "")
        require(isinstance(subnets, list) and len(subnets) == 2 and subnets[0] != subnets[1]
                and all(isinstance(s, str) and re.fullmatch("subnet-[0-9a-f]+", s) for s in subnets),
                "Configura MWAA_SUBNET_IDS con dos subredes distintas.")
        require(re.fullmatch("sg-[0-9a-f]+", group), "Revisa MWAA_SECURITY_GROUP_ID.")
        variables = {"lab": dict(aws_region=region, account_id=account, window_id=window,
                                 private_subnet_ids=sorted(subnets), security_group_id=group)}
    return Request(target, operation, account, region, variables)


def review(req, plan, sha):
    """Hash actions AND their values, excluding timestamps and per-session data sources."""
    require(not plan.get("errored") and plan.get("complete", True), "Plan incompleto.")
    changes = []
    for item in plan.get("resource_changes", []):
        if item["mode"] == "data":
            continue
        address, change = item["address"], item["change"]
        actions = change["actions"]
        if actions == ["no-op"] and "previous_address" not in item:
            continue
        require(item["mode"] == "managed", "Tipo de cambio desconocido.")
        if req.operation == "destroy":
            allowed = DEV_RUNTIME if req.target == "dev" else MWAA_RUNTIME
            require(address in allowed and actions == ["delete"],
                    "Retirada bloqueada. Revisa los recursos persistentes, las etiquetas y el presupuesto.")
            if req.target == "mwaa-lab":
                before = change["before"]
                name = req.small_name
                identity = {
                    "aws_mwaa_environment": ("name", name),
                    "aws_iam_role": ("name", f"{name}-execution"),
                    "aws_iam_role_policy": ("role", f"{name}-execution"),
                    "aws_s3_object": ("key", f"labs/{name}/dags/hydrosim_glue.py"),
                    "aws_cloudwatch_log_group": ("name", f"airflow-{name}-{item.get('index')}"),
                }
                field, expected = identity[item["type"]]
                require(before.get(field) == expected, "El estado pertenece a otra ventana de MWAA.")
        else:
            require(actions in (["create"], ["update"], ["no-op"]),
                    "El plan incluye eliminaciones o reemplazos. Revisa la configuración y el estado.")
        changes.append(item)

    changes.sort(key=lambda c: c["address"])
    outputs = {k: v for k, v in plan.get("output_changes", {}).items() if v["actions"] != ["no-op"]}
    payload = [sha, req.target, req.operation, req.bucket, req.variables, changes, outputs]
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return digest, changes, outputs


def run(args, cwd=None):
    # The raw output can include state, input variables, API URLs or credentials.
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True, check=False)
    if result.returncode:
        diagnostic = result.stderr + result.stdout
        reason = next((key for key in ("AccessDenied", "NoSuchBucket", "EntityNotFoundException",
                                       "Error acquiring the state lock", "Saved plan is stale",
                                       "InvalidClientTokenId", "ResourceNotFoundException")
                       if key in diagnostic), "consulta el diagnóstico en una sesión privada")
        raise Blocked(f"Falló {' '.join(args[:2])} ({result.returncode}), {reason}.")
    return result.stdout


def aws(*args):
    return json.loads(run(["aws", *args, "--output", "json", "--no-cli-pager"]))


def dependencies(req, changes):
    deleting = req.operation == "destroy"
    if req.target == "dev" and not deleting:
        return
    small = {n for n in aws("mwaa", "list-environments")["Environments"]
             if n.startswith(f"{PROJECT}-small-")}
    if req.target == "mwaa-lab":
        if deleting:
            require(req.small_name not in small or any(c["type"] == "aws_mwaa_environment" for c in changes),
                    "MWAA está activo y falta en el plan. Comprueba el estado antes de continuar.")
        else:
            require(not small - {req.small_name}, "Retira la ventana anterior antes de abrir otra.")
            creating = any(c["type"] == "aws_mwaa_environment" and c["change"]["actions"] == ["create"]
                           for c in changes)
            require(not (creating and req.small_name in small),
                    "La ventana ya existe en AWS. Comprueba que el estado se haya migrado.")
            require(aws("glue", "get-job", "--job-name", GLUE_JOB)["Job"]["Name"] == GLUE_JOB,
                    "Activa Glue en dev antes de levantar MWAA.")
        return
    require(not small, "Retira MWAA Small antes de retirar dev.")
    for item in changes:
        if item["type"] == "aws_glue_job":
            states = aws("glue", "get-job-runs", "--job-name", GLUE_JOB, "--query", "JobRuns[].JobRunState")
            require(set(states) <= {"SUCCEEDED", "FAILED", "STOPPED", "TIMEOUT", "ERROR", "EXPIRED"},
                    "Espera a que terminen las ejecuciones de Glue.")
        if item["type"] == "aws_sfn_state_machine":
            running = aws("stepfunctions", "list-executions", "--state-machine-arn",
                          item["change"]["before"]["arn"], "--status-filter", "RUNNING", "--max-items", "1")
            require(not running["executions"], "Hay escenarios de Step Functions en ejecución.")


def summary(req, sha, changes, outputs, digest, path):
    lines = [f"## {req.operation} · {req.target} · {req.region}", f"Commit `{sha}`",
             "", f"Recursos con cambios **{len(changes)}** · salidas **{len(outputs)}**"]
    if req.target == "dev":
        lines.append("Se conservan S3, DynamoDB y el presupuesto configurado al retirar dev.")
    else:
        lines.append(f"Ventana `{req.small_name}`. Small genera cargos hasta su eliminación.")
    for item in changes:
        action = item["change"]["actions"][0]
        label = "move" if action == "no-op" else action
        fields = ""
        if action == "update":
            before = item["change"].get("before") or {}
            after = item["change"].get("after") or {}
            keys = [k for k in sorted(before.keys() | after.keys()) if before.get(k) != after.get(k)]
            fields = " · " + ", ".join(keys) if keys else ""
        lines.append(f"- **{label}** `{item['address']}`{fields}")
    lines += ["", f"Huella del plan `{digest}`"]
    with open(path, "a") as report:
        print("\n".join(lines), file=report)


def execute(req, stage, env):
    require(stage in ("plan", "deploy"), "Etapa desconocida.")
    sha = env["GITHUB_SHA"]
    if stage == "deploy":
        require(req.operation != "plan" and env.get("APPROVED_FINGERPRINT"),
                "Falta un plan aprobado para esta operación.")
    root = ROOTS / req.target
    with TemporaryDirectory() as tmp:
        variables = Path(tmp) / "inputs.tfvars.json"
        variables.write_text(json.dumps(req.variables))
        saved = str(Path(tmp) / "review.tfplan")
        run(["terraform", "init", "-input=false", "-lockfile=readonly",
             f"-backend-config=bucket={req.bucket}", f"-backend-config=region={req.region}",
             f'-backend-config=allowed_account_ids=["{req.account}"]'], root)
        run(["terraform", "validate"], root)
        mode = ["-destroy"] if req.target == "mwaa-lab" and req.operation == "destroy" else []
        run(["terraform", "plan", "-input=false", "-lock-timeout=5m", *mode,
             f"-var-file={variables}", f"-out={saved}"], root)
        plan = json.loads(run(["terraform", "show", "-json", saved], root))
        digest, changes, outputs = review(req, plan, sha)
        changed = bool(changes or outputs)
        if stage == "plan":
            summary(req, sha, changes, outputs, digest, env["GITHUB_STEP_SUMMARY"])
            dependencies(req, changes)
            with open(env["GITHUB_OUTPUT"], "a") as out:
                print(f"fingerprint={digest}\nchanged={str(changed).lower()}", file=out)
        else:
            require(changed and digest == env["APPROVED_FINGERPRINT"],
                    "El plan cambió tras la revisión. Inicia una solicitud nueva.")
            dependencies(req, changes)
            run(["terraform", "apply", "-input=false", "-lock-timeout=5m", saved], root)


def main():
    stage = sys.argv[1]
    try:
        req = request(os.environ)
        if stage != "check":
            execute(req, stage, os.environ)
            if stage == "deploy":
                print("Terraform aplicó el plan verificado.")
    except Blocked as exc:
        sys.exit(str(exc))
    except (OSError, ValueError, KeyError, TypeError):
        sys.exit("Revisa la configuración, los datos JSON y las herramientas del runner.")


if __name__ == "__main__":
    main()
