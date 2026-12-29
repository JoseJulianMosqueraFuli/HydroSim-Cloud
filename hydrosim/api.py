from __future__ import annotations

import json
import os
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore
from typing import Any
from urllib.parse import parse_qs, urlsplit

from hydrosim.advisor import search
from hydrosim.analytics import MAX_BYTES
from hydrosim.engine import run_engine
from hydrosim.repository import ScenarioRepository
from hydrosim.service import ScenarioService
from hydrosim.workspace import Workspace

MAX_REQUEST_BYTES = 65_536
SCENARIO_ID_PATTERN = re.compile(r"^[0-9a-f-]{36}$")
RUN_PATH = re.compile(r"/lab/runs/([0-9a-f]{32})(/report|/simulate)?")
ASSETS = {
    "/": ("console.html", "text/html"),
    "/console.css": ("console.css", "text/css"),
    "/console.js": ("console.js", "text/javascript"),
}


def create_service(database_path: str | None = None) -> ScenarioService:
    path = database_path or os.environ.get(
        "HYDROSIM_DB_PATH", "./data/scenarios.sqlite3"
    )
    max_workers = int(os.environ.get("HYDROSIM_MAX_WORKERS", "1"))
    if max_workers < 1 or max_workers > 4:
        raise ValueError("HYDROSIM_MAX_WORKERS must be between 1 and 4.")
    return ScenarioService(
        repository=ScenarioRepository(path),
        executor=ThreadPoolExecutor(max_workers=max_workers),
        engine_runner=run_engine,
    )


class RequestError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        super().__init__(message)


class ScenarioRequestHandler(BaseHTTPRequestHandler):
    service: ScenarioService
    workspace: Workspace
    lab_slot: BoundedSemaphore
    timeout = 30

    def do_GET(self) -> None:
        self._dispatch()

    def do_POST(self) -> None:
        self._dispatch()

    def _dispatch(self) -> None:
        try:
            request = urlsplit(self.path)
            if self.headers.get("Sec-Fetch-Site") == "cross-site" and self.command == "POST":
                raise RequestError(403, "Solo se admiten escrituras desde el mismo sitio.")
            path = request.path
            if path.startswith("/lab/runs"):
                # Bound memory before reading up to 16 MiB of telemetry.
                if not self.lab_slot.acquire(blocking=False):
                    raise RequestError(429, "El laboratorio está ocupado. Intenta de nuevo.")
                try:
                    self._runs(path)
                finally:
                    self.lab_slot.release()
            elif self.command == "GET":
                self._get(path, request.query)
            elif path == "/scenarios":
                self._send_json(202, self.service.submit(self._body()))
            else:
                raise RequestError(404, "Route not found.")
        except RequestError as error:
            self._send_json(error.status, {"error": str(error)})
        except FileNotFoundError:
            self._send_json(404, {"error": "No se encontró la ejecución o uno de sus archivos."})
        except UnicodeError:
            self._send_json(400, {"error": "Se requiere texto UTF-8."})
        except (ValueError, RecursionError) as error:
            self._send_json(400, {"error": str(error)})
        except (BrokenPipeError, ConnectionResetError):
            return
        except (RuntimeError, OSError, sqlite3.Error):
            self._send_json(503, {"error": "Servicio local no disponible. Revisa datos y permisos."})

    def _get(self, path: str, query: str) -> None:
        if path in ASSETS:
            filename, mime = ASSETS[path]
            self._send(200, mime, Path(__file__).with_name(filename).read_bytes())
        elif path == "/health":
            self._send_json(200, {"status": "ok"})
        elif path == "/lab/advisor":
            params = parse_qs(query, keep_blank_values=True, max_num_fields=2)
            if set(params) - {"q", "exam"} or any(len(v) != 1 for v in params.values()):
                raise ValueError("Parámetros de búsqueda inválidos.")
            results = search(params.get("q", [""])[0], exam=params.get("exam", [None])[0])
            self._send_json(200, {"results": results})
        elif path.startswith("/scenarios/"):
            scenario_id = path.removeprefix("/scenarios/")
            if not SCENARIO_ID_PATTERN.fullmatch(scenario_id):
                raise RequestError(400, "Invalid scenario id.")
            scenario = self.service.get(scenario_id)
            if scenario is None:
                raise RequestError(404, "Scenario not found.")
            self._send_json(200, scenario)
        else:
            raise RequestError(404, "Route not found.")

    def _runs(self, path: str) -> None:
        if path == "/lab/runs":
            if self.command == "POST":
                self._send_json(201, self.workspace.create(self._body(allow_jsonl=True)))
            else:
                self._send_json(200, {"runs": self.workspace.recent()})
            return
        match = RUN_PATH.fullmatch(path)
        if not match:
            raise RequestError(404, "Route not found.")
        run_id, action = match.groups()
        if self.command == "POST" and action == "/simulate":
            payload = self.workspace.scenario(run_id, self._body())
            self._send_json(202, self.service.submit(payload))
        elif self.command == "GET" and action is None:
            self._send_json(200, self.workspace.details(run_id))
        elif self.command == "GET" and action == "/report":
            self._send(200, "text/html", self.workspace.dashboard(run_id).encode(), report=True)
        else:
            raise RequestError(405, "Method not allowed.")

    def _body(self, *, allow_jsonl: bool = False) -> Any:
        lengths = self.headers.get_all("Content-Length", [])
        if (len(lengths) != 1 or not lengths[0].isdecimal()
                or self.headers.get("Transfer-Encoding")):
            raise RequestError(400, "Content-Length is required.")
        size = int(lengths[0])
        mime = self.headers.get_content_type()
        jsonl = allow_jsonl and mime == "application/x-ndjson"
        if size > (MAX_BYTES if jsonl else MAX_REQUEST_BYTES):
            raise RequestError(413, "Request body is too large.")
        if not jsonl and mime != "application/json":
            raise RequestError(415, "Se esperaba application/json o un lote application/x-ndjson.")
        body = self.rfile.read(size)
        if len(body) != size:
            raise RequestError(400, "Datos incompletos.")
        if jsonl:
            return body
        try:
            return json.loads(body.decode("utf-8"))
        except (ValueError, RecursionError):
            raise RequestError(400, "Request body must contain valid JSON.") from None

    def _send_json(self, status: int, body: dict[str, Any]) -> None:
        self._send(status, "application/json", json.dumps(body, allow_nan=False).encode())

    def _send(self, status: int, mime: str, data: bytes, *, report: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        policy = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; "
        if report:
            policy += "script-src 'unsafe-inline'; style-src 'unsafe-inline'"
        elif mime == "text/html":
            policy += "script-src 'self'; style-src 'self'; connect-src 'self'"
        self.send_header("Content-Security-Policy", policy)
        self.end_headers()
        self.wfile.write(data)

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        # Do not persist study questions in HTTP logs.
        self.log_message("%s %s %s", self.command, self.path.partition("?")[0], code)


def create_server(host: str, port: int, service: ScenarioService, root: Path) -> ThreadingHTTPServer:
    handler = type(
        "ConfiguredScenarioRequestHandler",
        (ScenarioRequestHandler,),
        {"service": service, "workspace": Workspace(root), "lab_slot": BoundedSemaphore(1)},
    )
    return ThreadingHTTPServer((host, port), handler)


def serve() -> None:
    host = os.environ.get("HYDROSIM_HOST", "127.0.0.1")
    port = int(os.environ.get("HYDROSIM_PORT", "8080"))
    root = Path(os.environ.get("HYDROSIM_LAB_ROOT", "data/lab"))
    service = create_service()
    with create_server(host, port, service, root) as server:
        print(f"HydroSim Cloud · http://{host}:{server.server_port}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("Shutting down HydroSim API.")
        finally:
            service.executor.shutdown(wait=True)


if __name__ == "__main__":
    serve()
