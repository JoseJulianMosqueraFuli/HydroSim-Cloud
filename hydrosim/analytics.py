"""Bounded local reference implementation for telemetry v1."""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from hydrosim.telemetry import parse_event

MAX_BYTES = 16 * 1024 * 1024
MAX_ROWS = 50_000
HOURS = [f"{hour:02}:00:00Z" for hour in range(24)]


def jsonl(rows: list[dict]) -> bytes:
    return "".join(
        json.dumps(row, separators=(",", ":"), sort_keys=True, allow_nan=False) + "\n"
        for row in rows
    ).encode()


def synthetic(days: int = 14) -> bytes:
    """Two hourly series with different slopes and a small reproducible quality incident."""
    if not 1 <= days <= 365:
        raise ValueError("Se esperan entre 1 y 365 días.")
    start = datetime(2026, 1, 1, tzinfo=UTC)
    rows = []
    for hour in range(24 * days):
        timestamp = (start + timedelta(hours=hour)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for station in (1, 2):
            day = hour // 24
            trend = day * 0.35 if station == 1 else (day % 7) * 0.8
            rows.append({
                "schema_version": 1,
                "event_id": f"e-{len(rows):06}",
                "station_id": f"st-{station:02}",
                "reach": f"rio-{station:02}",
                "observed_at": timestamp,
                "flow_rate_cms": round(22 * station + trend + (hour % 24) / 4, 3),
            })
    rows.extend([
        rows[0],
        dict(rows[0], event_id="bad", flow_rate_cms=-1),
        dict(rows[0], event_id="collision"),
        dict(rows[0], event_id="collision", flow_rate_cms=42),
    ])
    return jsonl(rows)


def read_input(path: Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("El lote supera los 16 MiB.")
    return data


def _aggregate(events: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    for row in events:
        key = row["station_id"], row["reach"], row["observed_at"][:10]
        groups[key].append(Decimal(str(row["flow_rate_cms"])))
    gold = []
    for (station, reach, day), flows in sorted(groups.items()):
        avg = (sum(flows) / len(flows)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        gold.append({
            "station_id": station, "reach": reach, "day": day, "samples": len(flows),
            "min_flow_cms": float(min(flows)), "mean_flow_cms": float(avg),
            "max_flow_cms": float(max(flows)),
        })
    return gold


@dataclass
class Batch:
    batch_id: str
    silver: list[dict]
    gold: list[dict]
    quarantine: list[dict]
    quality: dict[str, Any]

    def report(self) -> dict:
        """Shared subset of the Spark report for exact result reconciliation."""
        return {
            "batch_id": self.batch_id,
            "gold_sha256": hashlib.sha256(jsonl(self.gold)).hexdigest(),
            "gold_rows": len(self.gold),
            "silver_rows": len(self.silver),
            "rejected_rows": self.quality["rejected"],
            "duplicate_rows": self.quality["duplicates"],
            "input_rows": self.quality["received"],
        }


def transform(data: bytes) -> Batch:
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Se espera un lote de 1 byte a 16 MiB.")
    if data.count(b"\n") + int(not data.endswith(b"\n")) > MAX_ROWS:
        raise ValueError("El lote supera las 50 000 líneas.")
    lines = data.decode("utf-8").replace("\r\n", "\n").removesuffix("\n").split("\n")
    if any("\r" in line for line in lines):
        raise ValueError("Usa terminadores LF o CRLF.")

    by_id = defaultdict(list)
    quarantine = []
    for number, line in enumerate(lines, 1):
        try:
            event = parse_event(line)
        except ValueError as error:
            quarantine.append({"line": number, "reason": str(error)})
        else:
            by_id[event["event_id"]].append((number, event))

    silver = []
    duplicates = 0
    for key in sorted(by_id):
        versions = by_id[key]
        first = versions[0][1]
        if any(row != first for _, row in versions):
            quarantine.extend(
                {"line": number, "reason": "conflicting_event_id"} for number, _ in versions
            )
        else:
            silver.append(first)
            duplicates += len(versions) - 1

    quality = {
        "received": len(lines),
        "accepted": len(silver),
        "duplicates": duplicates,
        "rejected": len(quarantine),
        "reasons": dict(Counter(row["reason"] for row in quarantine)),
    }
    return Batch(hashlib.sha256(data).hexdigest(), silver, _aggregate(silver), quarantine, quality)


def hourly_series(batch: Batch) -> list[dict]:
    """Reject incomplete days, duplicate hours and subhourly samples. Never interpolate."""
    groups = defaultdict(list)
    for event in batch.silver:
        timestamp = event["observed_at"]
        key = event["station_id"], event["reach"], timestamp[:10]
        groups[key].append((timestamp[11:], event["flow_rate_cms"]))
    series = []
    for (station, reach, day), points in sorted(groups.items()):
        points.sort()
        if [time for time, _ in points] == HOURS:
            series.append({
                "station_id": station, "reach": reach, "day": day,
                "inflow_cms": [flow for _, flow in points],
            })
    return series
