from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from hydrosim.analytics import jsonl, synthetic, transform
from hydrosim.sql_analytics import compare_sql, main


class SqlAnalyticsTests(unittest.TestCase):
    def test_reconciles_validated_silver_and_counts_station_days(self):
        batch = transform(synthetic(14))
        result = compare_sql(batch)
        self.assertTrue(result["matched"])
        self.assertEqual(result["gold_rows"], 28)
        self.assertEqual(result["complete_days"], 28)
        self.assertEqual(result["gold_sha256"], batch.report()["gold_sha256"])
        self.assertGreaterEqual(result["elapsed_ms"], 0.0)

    def test_rounds_half_up_at_both_ends_and_groups_reaches(self):
        base = transform(synthetic(1)).silver[0]
        rows = []
        for reach, values in (
            ("low", [0, 0.001]), ("high", [999999.999, 1000000]),
            ("down", [0.001, 0, 0]), ("up", [0, 0.001, 0.001]),
        ):
            for flow in values:
                rows.append(dict(base, event_id=f"e-{len(rows)}", reach=reach, flow_rate_cms=flow))
        batch = transform(jsonl(rows[::-1]))
        self.assertEqual(
            {r["reach"]: r["mean_flow_cms"] for r in batch.gold},
            {"low": 0.001, "high": 1_000_000, "down": 0, "up": 0.001},
        )
        self.assertTrue(compare_sql(batch)["matched"])

    def test_complete_requires_exactly_one_reading_at_each_full_hour(self):
        day = [r for r in transform(synthetic(1)).silver if r["station_id"] == "st-01"]
        for records in (
            day[:-1],
            day + [dict(day[0], event_id="extra")],
            day[:-1] + [dict(day[0], event_id="repeated-hour")],
            day[:-1] + [dict(day[-1], observed_at="2026-01-01T23:00:01Z")],
            day[:-1] + [dict(day[-1], observed_at="2026-01-01T23:30:00Z")],
        ):
            with self.subTest(last=records[-1]["observed_at"], count=len(records)):
                result = compare_sql(transform(jsonl(records)))
                self.assertTrue(result["matched"])
                self.assertEqual(result["complete_days"], 0)

    def test_quarantined_only_has_empty_matching_output(self):
        result = compare_sql(transform(b"{}\n"))
        self.assertTrue(result["matched"])
        self.assertEqual(result["gold_rows"], 0)
        self.assertEqual(result["complete_days"], 0)

    def test_cli_compares_actual_sql_output_and_exits_nonzero_on_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl"
            path.write_bytes(synthetic(1))
            with redirect_stdout(io.StringIO()) as output:
                main(["--input", str(path)])
            success = json.loads(output.getvalue())
            self.assertTrue(success["matched"])
            corrupted = transform(path.read_bytes())
            corrupted.gold[0]["samples"] = 0
            with (
                patch("hydrosim.sql_analytics.transform", return_value=corrupted),
                redirect_stdout(io.StringIO()) as output,
                redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as failure,
            ):
                main(["--input", str(path)])
            self.assertEqual(failure.exception.code, 1)
            mismatch = json.loads(output.getvalue())
            self.assertFalse(mismatch["matched"])
            self.assertEqual(mismatch["gold_sha256"], success["gold_sha256"])
