from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from hydrosim.analytics import jsonl, synthetic, transform
from hydrosim.forecast import evaluate
from hydrosim.lab import compare, main, run
from hydrosim.service import normalize_scenario
from hydrosim.telemetry import parse_event


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        self.event = json.loads(synthetic(1).splitlines()[0])

    def test_contract_rejects_invalid_telemetry(self):
        for field, value in (
            ("schema_version", True), ("schema_version", 1.0), ("event_id", ""),
            ("reach", "../st"), ("station_id", "a" * 65), ("extra", "text"),
            ("observed_at", "2026-02-29T00:00:00Z"), ("observed_at", "2026-01-01"),
            ("flow_rate_cms", float("nan")), ("flow_rate_cms", float("inf")),
            ("flow_rate_cms", False), ("flow_rate_cms", "1"), ("flow_rate_cms", -1),
            ("flow_rate_cms", 1_000_001), ("flow_rate_cms", 0.0001),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                parse_event(json.dumps({**self.event, field: value}))
        with self.assertRaisesRegex(ValueError, "duplicate_field"):
            parse_event('{"extra": 0, "extra": 1}')
        with self.assertRaisesRegex(ValueError, "line_too_long"):
            parse_event("é" * 1025)

    def test_conflicts_quarantine_every_copy_and_order_does_not_change_gold(self):
        a = dict(self.event, event_id="a", flow_rate_cms=0.001)
        b = dict(self.event, event_id="b", flow_rate_cms=0)
        rows = [self.event, a, self.event, b, dict(self.event, reach="other"), b]
        batch = transform(jsonl(rows))
        reversed_batch = transform(jsonl(rows[::-1]))
        self.assertEqual(batch.quality, {
            "received": 6, "accepted": 2, "duplicates": 1, "rejected": 3,
            "reasons": {"conflicting_event_id": 3},
        })
        self.assertEqual(batch.gold[0]["mean_flow_cms"], 0.001)
        self.assertEqual(batch.gold, reversed_batch.gold)
        self.assertNotEqual(batch.batch_id, reversed_batch.batch_id)

    def test_transport_boundaries(self):
        for data in (b"", b"\n" * 50_001, b"\xff", b"one\rtwo"):
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                transform(data)
        raw = synthetic(1)
        self.assertEqual(transform(raw).gold, transform(raw.replace(b"\n", b"\r\n")).gold)
        for days in (0, 366):
            with self.assertRaises(ValueError):
                synthetic(days)

    def test_time_split_has_no_future_leakage_and_uses_each_station(self):
        gold = transform(synthetic()).gold
        first, second = evaluate(gold)["series"]
        self.assertTrue(first["beats_baseline"])
        self.assertFalse(second["beats_baseline"])
        self.assertEqual(first["test_from"], "2026-01-11")
        gold[12]["mean_flow_cms"] += 100
        changed = evaluate(gold)["series"][0]
        self.assertEqual(first["slope"], changed["slope"])
        self.assertGreater(changed["trend_mae_cms"], first["trend_mae_cms"])
        self.assertEqual(evaluate(gold[:6])["skipped"]["too_short"], 1)
        self.assertEqual(evaluate(gold[:5] + gold[6:])["skipped"]["gaps"], 1)


class LabTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_demo_from_gold_and_repeatable_report(self):
        with redirect_stdout(io.StringIO()) as stdout:
            main(["run", "--root", str(self.root)])
        info = json.loads(stdout.getvalue())
        output = Path(info["output"])
        raw = Path(info["raw"]).read_bytes()
        scenario = normalize_scenario(json.loads((output / "scenario.json").read_bytes()))
        result = json.loads((output / "result.json").read_bytes())
        self.assertFalse(result["is_engineering_result"])
        self.assertEqual(result["received_parameters"], scenario["parameters"])
        self.assertEqual(scenario["parameters"]["day"], "2026-01-14")
        self.assertEqual(scenario["parameters"]["flow_rate_cms"], 29.425)
        self.assertEqual(scenario["parameters"]["batch_id"], info["batch_id"])
        rerun = run(raw, self.root, task="quality")
        self.assertNotEqual(info["output"], rerun["output"])
        self.assertEqual(info["raw"], rerun["raw"])
        self.assertTrue(compare(raw, rerun)["matched"])
        self.assertNotIn("__LAB_DATA__", Path(info["dashboard"]).read_text(encoding="utf-8"))
        for wrong in ({"gold_sha256": "other"}, {"duplicate_rows": True}, {"silver_rows": 0}):
            with self.assertRaises(ValueError):
                compare(raw, {**info, **wrong})

    def test_all_invalid_has_diagnostics_but_no_scenario(self):
        info = run(b"bad\n{}\n", self.root)
        out = Path(info["output"])
        self.assertFalse((out / "scenario.json").exists())
        self.assertFalse((out / "result.json").exists())
        self.assertEqual(len((out / "quarantine.jsonl").read_bytes().splitlines()), 2)
        self.assertEqual(info["gold_rows"], 0)

    def test_mwaa_migration_requires_two_matching_independent_runs(self):
        data = synthetic(1)
        small = dict(transform(data).report(), run_id="small")
        serverless = dict(small, run_id="serverless")
        verified = compare(data, serverless, previous=small, expected_run_id="serverless")
        self.assertEqual(verified["matched_runs"], ["small", "serverless"])
        with self.assertRaisesRegex(ValueError, "intento esperado"):
            compare(data, serverless, expected_run_id="stale")
        for previous in (serverless, dict(small, run_id=""), dict(small, gold_rows=3)):
            with self.subTest(previous=previous), self.assertRaises(ValueError):
                compare(data, serverless, previous=previous)
        empty = transform(b"bad").report()
        with self.assertRaisesRegex(ValueError, "Faltan datos"):
            compare(b"bad", dict(empty, run_id="b"), previous=dict(empty, run_id="a"))

    def test_archive_tampering_is_detected(self):
        data = synthetic(1)
        raw = Path(run(data, self.root)["raw"])
        raw.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "archivado"):
            run(data, self.root)
        self.assertEqual(raw.read_bytes(), b"changed")

    def test_failed_review_does_not_publish_partial_results(self):
        with patch("hydrosim.lab.generate_insight", side_effect=RuntimeError("offline")):
            with self.assertRaises(RuntimeError):
                run(synthetic(1), self.root, model_id="fake")
        self.assertEqual(list((self.root / "runs").iterdir()), [])
        self.assertEqual(len(list((self.root / "raw").glob("*/events.jsonl"))), 1)
