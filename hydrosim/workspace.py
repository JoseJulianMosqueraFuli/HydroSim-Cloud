"""Local lab operations shared by HTTP requests and the CLI's artifact store."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from hydrosim import lab
from hydrosim.analytics import Batch, hourly_series, read_input, synthetic, transform
from hydrosim.forecast import evaluate
from hydrosim.sql_analytics import compare_sql

RUN_ID = re.compile("[0-9a-f]{32}")


class Workspace:
    def __init__(self, root: Path):
        self.root = root
        self.runs = root / "runs"

    def _report(self, run_id: str) -> dict:
        if not RUN_ID.fullmatch(run_id):
            raise ValueError("Identificador de ejecución inválido.")
        report = json.loads(read_input(self.runs / run_id / "report.json"))
        if (not isinstance(report, dict) or report.get("run_id") != run_id
                or not isinstance(report.get("batch_id"), str)
                or not re.fullmatch("[0-9a-f]{64}", report["batch_id"])
                or not isinstance(report.get("created_at"), str)
                or type(report.get("input_rows")) is not int):
            raise ValueError("Metadatos de ejecución inválidos.")
        datetime.fromisoformat(report["created_at"])
        return report

    def recent(self) -> list[dict]:
        if not self.runs.exists():
            return []
        entries = []
        for path in self.runs.iterdir():
            if not RUN_ID.fullmatch(path.name):
                continue
            try:
                report = self._report(path.name)
            except (OSError, ValueError, RecursionError):
                continue  # One damaged report must not hide other runs.
            entries.append({k: report[k] for k in ("run_id", "created_at", "input_rows")})
        return sorted(entries, key=lambda item: item["created_at"], reverse=True)[:25]

    def create(self, source: bytes | dict) -> dict:
        if isinstance(source, bytes):
            raw = source
        elif (isinstance(source, dict) and source.keys() == {"days"}
              and type(source["days"]) is int):
            raw = synthetic(source["days"])
        else:
            raise ValueError("Envía un objeto con days entero o un archivo JSONL.")
        # The UI never accepts a filesystem path, model identifier or cloud arguments.
        info = lab.run(raw, self.root)
        return {"run_id": info["run_id"], "batch_id": info["batch_id"]}

    def _verified(self, run_id: str) -> Batch:
        report = self._report(run_id)
        batch = transform(read_input(self.root / "raw" / report["batch_id"] / "events.jsonl"))
        lab.check_report(batch.report(), report)
        return batch

    def details(self, run_id: str) -> dict:
        batch = self._verified(run_id)
        series = hourly_series(batch)
        sql = compare_sql(batch)
        if not sql["matched"] or len(series) != sql["complete_days"]:
            raise ValueError("Python y SQLite no coinciden. Revisa los agregados y las horas.")
        return {
            "run_id": run_id, **batch.report(), "quality": batch.quality, "sql": sql,
            "series": series, "models": evaluate(batch.gold)["series"],
        }

    def dashboard(self, run_id: str) -> str:
        batch = self._verified(run_id)
        # Rebuild using the bundled template. Never serve executable files from an upload.
        insight = json.loads(read_input(self.runs / run_id / "insights.json"))
        if not isinstance(insight, dict) or not all(
            isinstance(insight.get(k), str) for k in ("provider", "text")
        ):
            raise ValueError("Resumen de ejecución inválido.")
        return lab.dashboard(batch, insight, evaluate(batch.gold))

    def scenario(self, run_id: str, request: dict) -> dict:
        fields = {"station_id", "reach", "day", "capacity_m3", "initial_m3", "release_cms"}
        if not isinstance(request, dict) or request.keys() != fields:
            raise ValueError("Selecciona estación, tramo, fecha y parámetros de balance.")
        # Recompute on submit. The client never decides which flows were observed.
        for item in hourly_series(self._verified(run_id)):
            if all(item[k] == request[k] for k in ("station_id", "reach", "day")):
                return lab.reservoir_scenario(
                    run_id, item, capacity=request["capacity_m3"],
                    initial=request["initial_m3"], release=request["release_cms"],
                )
        raise ValueError("Se requieren 24 lecturas distintas en punto para el día UTC elegido.")
