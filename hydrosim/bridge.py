"""Submit one demo or reservoir scenario and verify the API result locally."""
from __future__ import annotations

import argparse
import http.client
import json
import re
import time
from contextlib import closing
from pathlib import Path
from uuid import UUID

from hydrosim.engine import run_engine
from hydrosim.service import normalize_scenario

MAX_BODY = 65_536


def _aws_signer(api_id, region, owner, host):
    try:
        import boto3
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        raise RuntimeError("Instala el extra aws para ejecutar contra API Gateway.") from None

    try:
        session = boto3.Session(region_name=region)
        config = Config(ignore_configured_endpoint_urls=True, connect_timeout=5, read_timeout=10,
                        retries={"total_max_attempts": 1})
        if session.client("sts", config=config).get_caller_identity()["Account"] != owner:
            raise ValueError("La cuenta activa no coincide con la esperada.")
        api = session.client("apigatewayv2", config=config).get_api(ApiId=api_id)
        if (api.get("ApiId") != api_id or api.get("ApiEndpoint") != f"https://{host}"
                or api.get("ProtocolType") != "HTTP" or api.get("DisableExecuteApiEndpoint")):
            raise ValueError("El endpoint verificado no coincide con la HTTP API solicitada.")
        credentials = session.get_credentials()
        if credentials is None:
            raise ValueError("No hay credenciales de AWS.")
        auth = SigV4Auth(credentials.get_frozen_credentials(), "execute-api", region)
    except (BotoCoreError, ClientError, KeyError) as error:
        raise RuntimeError(f"No se pudo verificar la API ({type(error).__name__}).") from None

    def sign(method, path, headers, body):
        request = AWSRequest(method=method, url=f"https://{host}{path}", headers=headers, data=body)
        auth.add_auth(request)
        return dict(request.headers.items())

    return sign


def _encode(value):
    # JSON comparison distinguishes booleans from 0 and 1.
    return json.dumps(value, allow_nan=False, separators=(",", ":"), sort_keys=True).encode()


def _request(host, sign, path, timeout, body=None):
    method = "POST" if body is not None else "GET"
    headers = {"Host": host, "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if sign:
        headers = sign(method, path, headers, body)
    # http.client sends exactly one request, with no redirect or POST retry.
    connection = http.client.HTTPSConnection if sign else http.client.HTTPConnection
    with closing(connection(host, timeout=min(timeout, 10))) as conn:
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        if method == "GET" and response.status == 404:
            return None  # The first DynamoDB read may lag the successful write.
        if response.status != (202 if method == "POST" else 200):
            raise RuntimeError(f"{method} recibió HTTP {response.status}.")
        raw = response.read(2 * MAX_BODY + 1)
    if len(raw) > 2 * MAX_BODY:
        raise ValueError("Respuesta demasiado grande.")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Respuesta inválida.")
    return value


def run(payload, *, local_port=None, api_id=None, region=None, expected_owner=None,
        execute=False, timeout=60):
    scenario = normalize_scenario(payload)
    if scenario["engine"] not in {"demo", "reservoir"}:
        raise ValueError("Solo se admiten demo y reservoir.")
    if not 1 <= timeout <= 300:
        raise ValueError("El tiempo de espera debe estar entre 1 y 300 segundos.")
    expected = run_engine(scenario["engine"], scenario["parameters"])
    host = endpoint = None
    aws = any(value is not None for value in (api_id, region, expected_owner))
    if local_port is not None:
        if aws or not 1 <= local_port <= 65535:
            raise ValueError("Usa solo un puerto local válido.")
        host = f"127.0.0.1:{local_port}"
        endpoint = f"http://{host}"
    elif aws:
        if not (re.fullmatch("[a-z0-9]{10}", api_id or "")
                and re.fullmatch("[a-z]{2}-[a-z]+-[0-9]+", region or "")
                and re.fullmatch("[0-9]{12}", expected_owner or "")):
            raise ValueError("Indica el ID de API, región y cuenta esperada.")
        host = f"{api_id}.execute-api.{region}.amazonaws.com"
        endpoint = f"https://{host}"
    if not execute:
        return {"dry_run": True, "endpoint": endpoint, "engine": scenario["engine"],
                "expected": expected}
    if host is None:
        raise ValueError("Se requiere un destino explícito para --execute.")
    sign = _aws_signer(api_id, region, expected_owner, host) if aws else None
    deadline = time.monotonic() + timeout
    try:
        accepted = _request(host, sign, "/scenarios", timeout, _encode(scenario))
        sid = accepted.get("scenario_id")
        if not isinstance(sid, str) or str(UUID(sid)) != sid:
            raise ValueError("ID inválido.")
    except (ValueError, RuntimeError, http.client.HTTPException, OSError, RecursionError) as error:
        detail = str(error) if isinstance(error, RuntimeError) else type(error).__name__
        raise RuntimeError(f"POST sin confirmación ({detail}). Verifica antes de repetir.") from None

    try:
        while (remaining := deadline - time.monotonic()) > 0:
            current = _request(host, sign, f"/scenarios/{sid}", remaining)
            if current is not None:
                if current.get("scenario_id") != sid:
                    raise ValueError("La respuesta pertenece a otro escenario.")
                if current.get("status") == "SUCCEEDED":
                    submitted = {key: current.get(key) for key in scenario}
                    if _encode(submitted) != _encode(scenario) or _encode(current.get("result")) != _encode(expected):
                        raise ValueError("La entrada o el resultado difiere de la referencia local.")
                    return {"dry_run": False, "endpoint": endpoint, "scenario_id": sid,
                            "status": "SUCCEEDED", "matched": True, "result": expected}
                if current.get("status") not in ("QUEUED", "RUNNING"):
                    raise ValueError("Escenario fallido o estado desconocido.")
            time.sleep(max(0, min(1, deadline - time.monotonic())))
        raise TimeoutError("Espera agotada. El escenario puede seguir activo.")
    except (ValueError, RuntimeError, http.client.HTTPException, OSError, RecursionError) as error:
        raise RuntimeError(f"scenario_id={sid} · {error}") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--local-port", type=int)
    parser.add_argument("--api-id")
    parser.add_argument("--region")
    parser.add_argument("--expected-owner")
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--execute", action="store_true", help="Enviar una solicitud a la API.")
    args = vars(parser.parse_args(argv))
    try:
        with args.pop("input").open("rb") as source:
            raw = source.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            raise ValueError("La entrada supera 64 KiB.")
        print(json.dumps(run(json.loads(raw), **args), indent=2, allow_nan=False))
    except (ValueError, RuntimeError, OSError, RecursionError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
