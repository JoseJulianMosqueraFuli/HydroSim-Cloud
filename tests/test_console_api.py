"""Exercise the local JSON API over loopback with an isolated lab and SQLite."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from hydrosim import analytics, api


BALANCE = {
    "station_id": "st-01", "reach": "rio-01", "day": "2026-01-01",
    "capacity_m3": 100_000, "initial_m3": 1_000, "release_cms": 10,
}
NDJSON = "application/x-ndjson"


class ConsoleApiTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        service = api.create_service(str(self.root / "scenarios.sqlite3"))
        self.addCleanup(service.executor.shutdown, wait=True)
        try:
            self.server = api.create_server("127.0.0.1", 0, service, self.root)
        except PermissionError as error:
            self.skipTest(f"Loopback socket binding not permitted: {error}")
        self.addCleanup(self.server.server_close)
        worker = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)
        self.logs = self.enterContext(patch.object(api.ScenarioRequestHandler, "log_message"))

    def request(self, method, path, status=200, body=None, mime="application/json", **headers):
        if body is not None:
            headers["Content-Type"] = mime
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
        client = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            client.request(method, path, body=body, headers=headers)
            response = client.getresponse()
            data = response.read()
            self.assertEqual(response.status, status, data[:300])
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            self.assertEqual(len(data), int(response.getheader("Content-Length")))
            if response.headers.get_content_type() == "text/html":
                self.assertIn("default-src 'none'", response.getheader("Content-Security-Policy"))
                return data.decode()
            self.assertEqual(response.headers.get_content_type(), "application/json")
            result = json.loads(data)
            if status >= 400:
                self.assertIn("error", result)
            return result
        finally:
            client.close()

    def create(self, days=1):
        return self.request("POST", "/lab/runs", 201, {"days": days})

    def test_jsonl_and_synthetic_agree_but_have_independent_history(self):
        self.assertEqual(self.request("GET", "/health"), {"status": "ok"})
        self.assertEqual(self.request("GET", "/lab/runs")["runs"], [])
        first = self.create(14)
        raw = analytics.synthetic(14)  # exceeds the ordinary JSON request limit
        self.assertGreater(len(raw), api.MAX_REQUEST_BYTES)
        second = self.request("POST", "/lab/runs", 201, raw, NDJSON)
        self.assertEqual(first["batch_id"], second["batch_id"])
        self.assertNotEqual(first["run_id"], second["run_id"])
        details = self.request("GET", "/lab/runs/" + second["run_id"])
        self.assertEqual(details["quality"]["accepted"], 672)
        self.assertEqual(details["quality"]["rejected"], 3)
        self.assertEqual(details["quality"]["duplicates"], 1)
        self.assertEqual(details["sql"]["gold_sha256"], details["gold_sha256"])
        self.assertTrue(details["sql"]["matched"])
        self.assertEqual(details["sql"]["complete_days"], 28)
        self.assertEqual(len(details["series"]), 28)
        history = self.request("GET", "/lab/runs")["runs"]
        self.assertEqual([item["run_id"] for item in history], [second["run_id"], first["run_id"]])
        self.assertNotIn(str(self.root), json.dumps(history))

    def test_simulation_recomputes_flows_and_returns_a_balanced_day(self):
        path = "/lab/runs/" + self.create()["run_id"] + "/simulate"
        self.request("POST", path, 400, dict(BALANCE, inflow_cms=[0] * 24))
        self.request("POST", path, 400, dict(BALANCE, initial_m3=200_000))
        scenario = self.request("POST", path, 202, BALANCE)
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            saved = self.request("GET", "/scenarios/" + scenario["scenario_id"])
            if saved["status"] in {"SUCCEEDED", "FAILED"}:
                break
            time.sleep(0.01)
        else:
            self.fail("The reservoir worker did not finish.")
        self.assertEqual(saved["status"], "SUCCEEDED")
        flows = [22 + hour / 4 for hour in range(24)]
        self.assertEqual(saved["parameters"]["inflow_cms"], flows)
        result = saved["result"]
        self.assertEqual(result["engine"], "reservoir")
        self.assertFalse(result["is_engineering_result"])
        self.assertEqual([row["inflow_cms"] for row in result["steps"]], flows)
        self.assertEqual(result["inflow_m3"], sum(flows) * 3600)
        self.assertEqual(result["released_m3"], 24 * 10 * 3600)
        self.assertEqual(result["final_m3"], BALANCE["capacity_m3"])
        self.assertEqual(result["spill_m3"], 1000 + sum(flows) * 3600 - 24 * 10 * 3600 - 100_000)
        self.assertEqual(result["residual_m3"], 0)

    def test_incomplete_and_duplicate_hours_are_not_simulatable(self):
        rows = [json.loads(line) for line in analytics.synthetic(1).splitlines()[:48:2]]
        for events in (rows[:-1], rows[:-1] + [dict(rows[0], event_id="extra")]):
            with self.subTest(size=len(events)):
                created = self.request("POST", "/lab/runs", 201, analytics.jsonl(events), NDJSON)
                path = "/lab/runs/" + created["run_id"]
                self.assertEqual(self.request("GET", path)["series"], [])
                self.request("POST", path + "/simulate", 400, BALANCE)

    def test_dashboard_is_rebuilt_and_tampered_raw_is_rejected(self):
        created = self.create()
        run_id = created["run_id"]
        path = "/lab/runs/" + run_id
        folder = self.root / "runs" / run_id
        (folder / "index.html").write_text("<script>untrusted()</script>", encoding="utf-8")
        report = self.request("GET", path + "/report")
        self.assertIn(created["batch_id"], report)
        self.assertNotIn("untrusted()", report)
        raw = self.root / "raw" / created["batch_id"] / "events.jsonl"
        raw.write_bytes(analytics.synthetic(2))
        self.request("GET", path, 400)
        self.request("GET", path + "/report", 400)
        self.request("POST", path + "/simulate", 400, BALANCE)
        raw.unlink()
        self.request("GET", path, 404)

    def test_damaged_metadata_does_not_hide_healthy_runs(self):
        first = self.create()
        second = self.create()
        folder = self.root / "runs" / second["run_id"]
        (folder / "report.json").write_bytes(b"{}")
        self.request("GET", "/lab/runs/" + second["run_id"], 400)
        runs = self.request("GET", "/lab/runs")["runs"]
        self.assertEqual([row["run_id"] for row in runs], [first["run_id"]])

    @patch("hydrosim.advisor._converse")
    @patch("hydrosim.insights._converse")
    def test_advisor_and_runs_stay_local(self, insight, advisor):
        hits = self.request("GET", "/lab/advisor?q=CodeDeploy&exam=DOP-C02")["results"]
        self.assertTrue(hits)
        self.assertEqual(hits[0]["source"], "docs/casos/devops.md")
        self.assertNotIn("CodeDeploy", str(self.logs.call_args_list))
        for query in ("q=", "q=a&q=b", "q=glue&model_id=cloud", "q=glue&exam=invalid"):
            self.request("GET", "/lab/advisor?" + query, 400)
        self.create()
        self.request("POST", "/lab/runs", 400, {"days": 1, "model_id": "cloud"})
        advisor.assert_not_called()
        insight.assert_not_called()

    def test_invalid_requests_and_routes_do_not_create_any_runs(self):
        for body in ({"days": 0}, {"days": 366}, {"days": True}, {"input": "other.jsonl"},
                     [], b"{", b"\xff"):
            with self.subTest(body=body):
                self.request("POST", "/lab/runs", 400, body)
        self.request("POST", "/lab/runs", 415, b"{}", "text/plain")
        self.request("POST", "/lab/runs", 400, b"", NDJSON)
        self.request("POST", "/lab/runs", 400, b"\xff", NDJSON)
        self.request("POST", "/lab/runs", 403, {"days": 1}, **{"Sec-Fetch-Site": "cross-site"})
        for mime, limit in [("application/json", api.MAX_REQUEST_BYTES), (NDJSON, analytics.MAX_BYTES)]:
            self.request("POST", "/lab/runs", 413, b"", mime, **{"Content-Length": str(limit + 1)})
        path = "/lab/runs/" + "a" * 32
        self.request("GET", path, 404)
        self.request("POST", path, 405, {})
        self.request("GET", path + "/simulate", 405)
        self.request("POST", path + "/report", 405, {})
        self.request("GET", "/lab/runs/../report", 404)
        self.assertEqual(self.request("GET", "/lab/runs")["runs"], [])
