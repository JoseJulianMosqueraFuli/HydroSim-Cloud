"""Reconcile Python's daily aggregates with an independent in-memory SQLite query."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from time import perf_counter

from hydrosim.analytics import Batch, jsonl, read_input, transform


# Silver timestamps are validated UTC seconds. Thousandths stay integral until
# after rounding. At 50,000 samples <= 10^9 each, twice the sum fits in int64.
_DAILY = """
    WITH daily AS (
        SELECT station_id, reach, substr(observed_at, 1, 10) AS day,
               COUNT(*) AS samples,
               MIN(flow_milli) AS low,
               SUM(flow_milli) AS total,
               MAX(flow_milli) AS high,
               COUNT(DISTINCT CASE WHEN substr(observed_at, 14) = ':00:00Z'
                                   THEN substr(observed_at, 12, 2) END) AS hours
        FROM silver
        GROUP BY station_id, reach, day
    )
    SELECT station_id, reach, day, samples,
           low / 1000.0 AS min_flow_cms,
           ((2 * total + samples) / (2 * samples)) / 1000.0 AS mean_flow_cms,
           high / 1000.0 AS max_flow_cms,
           samples = 24 AND hours = 24 AS complete
    FROM daily
    ORDER BY station_id, reach, day
"""


def compare_sql(batch: Batch) -> dict:
    """Time SQLite setup, silver import and aggregation, excluding reconciliation."""
    started = perf_counter()
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA temp_store = MEMORY")
        db.execute("""
            CREATE TABLE silver (
                station_id TEXT NOT NULL, reach TEXT NOT NULL,
                observed_at TEXT NOT NULL, flow_milli INTEGER NOT NULL
            )
        """)
        db.executemany(
            "INSERT INTO silver VALUES (?, ?, ?, ?)",
            ((row["station_id"], row["reach"], row["observed_at"],
              int(Decimal(str(row["flow_rate_cms"])) * 1000)) for row in batch.silver),
        )
        gold = [dict(row) for row in db.execute(_DAILY)]
    elapsed_ms = round((perf_counter() - started) * 1000, 3)
    complete_days = sum(row.pop("complete") for row in gold)
    encoded = jsonl(gold)
    return {
        "matched": encoded == jsonl(batch.gold),
        "gold_rows": len(gold),
        "gold_sha256": hashlib.sha256(encoded).hexdigest(),
        "elapsed_ms": elapsed_ms,
        "complete_days": complete_days,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Comparar los agregados diarios de SQLite y Python.")
    parser.add_argument("--input", type=Path, required=True, help="Archivo de eventos JSONL")
    args = parser.parse_args(argv)
    try:
        result = compare_sql(transform(read_input(args.input)))
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    if not result["matched"]:
        parser.exit(1, "Los agregados de SQLite y Python difieren.\n")


if __name__ == "__main__":
    main()
