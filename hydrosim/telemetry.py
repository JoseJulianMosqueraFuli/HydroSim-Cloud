"""Shared telemetry v1 contract. This module also runs on Spark executors."""
from __future__ import annotations

import json
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
FIELDS = {"schema_version", "event_id", "station_id", "reach", "observed_at", "flow_rate_cms"}
MAX_LINE_BYTES = 2048


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("duplicate_field")
    return row


def parse_event(line: str) -> dict[str, Any]:
    """Return a normalized event or raise ValueError with a stable quarantine code."""
    if len(line.encode("utf-8")) > MAX_LINE_BYTES:
        raise ValueError("line_too_long")
    try:
        row = json.loads(line, parse_float=Decimal, object_pairs_hook=_unique_fields)
    except (json.JSONDecodeError, RecursionError, InvalidOperation) as exc:
        raise ValueError("invalid_json") from exc
    if not isinstance(row, dict) or row.keys() != FIELDS:
        raise ValueError("invalid_fields")
    if type(row["schema_version"]) is not int or row["schema_version"] != 1:
        raise ValueError("invalid_version")
    for key in ("event_id", "station_id", "reach"):
        if not isinstance(row[key], str) or not ID.fullmatch(row[key]):
            raise ValueError(f"invalid_{key}")
    timestamp = row["observed_at"]
    if not isinstance(timestamp, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", timestamp
    ):
        raise ValueError("invalid_time")
    try:
        datetime.fromisoformat(timestamp)
    except ValueError as exc:
        raise ValueError("invalid_time") from exc

    flow = row["flow_rate_cms"]
    # json.loads decodes non-standard NaN and infinities as floats, bool is an int subclass.
    if type(flow) not in (int, Decimal) or not 0 <= flow <= 1_000_000:
        raise ValueError("invalid_flow")
    if Decimal(flow).quantize(Decimal("0.001")) != flow:
        raise ValueError("invalid_precision")
    row["flow_rate_cms"] = float(flow) if flow else 0.0
    return row
