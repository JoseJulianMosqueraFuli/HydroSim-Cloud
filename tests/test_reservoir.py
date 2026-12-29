from __future__ import annotations

import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from hydrosim.analytics import jsonl, synthetic
from hydrosim.engine import run_engine
from hydrosim.lab import run
from hydrosim.service import InvalidScenarioError, normalize_scenario


class ReservoirTests(unittest.TestCase):
    def setUp(self):
        self.example = json.loads(
            (Path(__file__).resolve().parents[1] / "examples/reservoir.json").read_bytes()
        )
        self.parameters = self.example["parameters"]

    def test_capacity_limited_then_water_limited(self):
        scenario = normalize_scenario(self.example)
        result = run_engine(scenario["engine"], scenario["parameters"])
        self.assertFalse(result["is_engineering_result"])
        self.assertEqual([r["storage_m3"] for r in result["steps"]], [3200, 10000, 4600, 0])
        self.assertEqual(result["inflow_m3"], 26100)
        self.assertEqual(result["spill_m3"], 4900)
        self.assertEqual(result["released_m3"], 26200)
        self.assertEqual(result["shortfall_m3"], 2600)
        self.assertEqual(result["residual_m3"], 0)

    def test_every_step_conserves_water_to_the_litre(self):
        params = dict(self.parameters, capacity_m3=10.599, initial_m3=0.001,
                      release_cms=0.002, inflow_cms=[0, 0.003, 0.001, 0.007] * 42)
        result = run_engine("reservoir", params)
        stored = Decimal("0.001")
        for step in result["steps"]:
            q = {k: Decimal(str(v)) for k, v in step.items()}
            stored += 3600 * q["inflow_cms"] - q["released_m3"] - q["spill_m3"]
            self.assertEqual(stored, q["storage_m3"])
            self.assertTrue(0 <= stored <= Decimal("10.599"))
            self.assertEqual(q["released_m3"] + q["shortfall_m3"], Decimal("7.2"))
        self.assertEqual(result["residual_m3"], 0)

    def test_invalid_requests_rejected_before_queue_and_by_worker(self):
        for change in (
            {"inflow_cms": []}, {"inflow_cms": [0]*169}, {"inflow_cms": "10"},
            {"inflow_cms": [True]}, {"inflow_cms": [float("nan")]}, {"initial_m3": -1},
            {"initial_m3": 10001}, {"capacity_m3": 0}, {"release_cms": float("inf")},
            {"inflow_cms": [1_000_001]}, {"release_cms": 0.0001}, {"other": "unknown"},
        ):
            parameters = {**self.parameters, **change}
            with self.subTest(change=change):
                with self.assertRaises(InvalidScenarioError):
                    normalize_scenario(dict(self.example, parameters=parameters))
                with self.assertRaises(ValueError):
                    run_engine("reservoir", parameters)

    def test_archived_scenario_uses_latest_complete_utc_day_in_order(self):
        raw = synthetic(2)
        rows = [json.loads(line) for line in raw.splitlines()[:96]]
        # The second day has one subhourly sample at both stations.
        for row in rows[-2:]:
            row["observed_at"] = "2026-01-02T23:05:00Z"
        with tempfile.TemporaryDirectory() as root:
            info = run(jsonl(rows[::-1]), Path(root))
            case = json.loads(Path(info["reservoir"]).read_bytes())
            self.assertIn("2026-01-01-st-01", case["name"])
            self.assertEqual(case["parameters"]["inflow_cms"], [22+i/4 for i in range(24)])
            result = json.loads((Path(info["output"]) / "balance.json").read_bytes())
            self.assertEqual(result, run_engine("reservoir", case["parameters"]))
            partial = run(jsonl(rows[:23]), Path(root))
            self.assertIsNone(partial["reservoir"])
            self.assertFalse((Path(partial["output"]) / "balance.json").exists())
