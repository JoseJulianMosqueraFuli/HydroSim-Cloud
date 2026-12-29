from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from hydrosim import api, bridge
from hydrosim.engine import run_engine

SID = "736c8b60-ea43-4499-a839-194c6009cc6a"
AWS = {"api_id": "a1b2c3d4e5", "region": "us-east-1", "expected_owner": "111122223333"}
HOST = "a1b2c3d4e5.execute-api.us-east-1.amazonaws.com"
DEMO = {"name": "prueba", "engine": "demo", "parameters": {"flow": 1}}
BALANCE = json.loads((Path(__file__).resolve().parents[1] / "examples/reservoir.json").read_bytes())


def reply(status, payload=None):
    response = Mock(status=status)
    response.read.return_value = json.dumps(payload).encode()
    return response


def success():
    return dict(DEMO, status="SUCCEEDED", scenario_id=SID, result=run_engine("demo", DEMO["parameters"]))


class BridgeTests(unittest.TestCase):
    @patch.object(bridge, "_aws_signer")
    @patch.object(bridge, "_request")
    def test_offline_by_default_and_reject_arbitrary_destinations(self, request, signer):
        self.assertEqual(bridge.run(BALANCE)["expected"]["residual_m3"], 0)
        self.assertTrue(bridge.run(DEMO, **AWS)["dry_run"])
        for args in [{}, {"local_port": 0}, {"local_port": 8080, **AWS},
                     dict(AWS, api_id="https://example.org"), dict(AWS, region="us-east-1/path"),
                     {"api_id": AWS["api_id"]}, {"local_port": 8080, "timeout": 999}]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                bridge.run(DEMO, execute=True, **args)
        with self.assertRaises(ValueError):
            bridge.run(dict(DEMO, engine="hec-ras"), local_port=8080, execute=True)
        request.assert_not_called()
        signer.assert_not_called()

    @patch.object(bridge.time, "sleep")
    @patch.object(bridge.http.client, "HTTPConnection")
    def test_one_post_even_with_delayed_visibility(self, connect, sleep):
        conn = connect.return_value
        conn.getresponse.side_effect = [
            reply(202, {"scenario_id": SID}), reply(404),
            reply(200, {"scenario_id": SID, "status": "QUEUED"}), reply(200, success()),
        ]
        result = bridge.run(DEMO, local_port=8080, execute=True)
        self.assertTrue(result["matched"])
        self.assertEqual([c.args[0] for c in conn.request.call_args_list], ["POST", "GET", "GET", "GET"])
        self.assertEqual(connect.call_args.args[0], "127.0.0.1:8080")
        self.assertEqual(conn.request.call_args.args[1], f"/scenarios/{SID}")

    @patch.object(bridge.http.client, "HTTPConnection")
    def test_post_never_follows_redirect_or_retries_on_loss(self, connect):
        conn = connect.return_value
        conn.getresponse.side_effect = [reply(307), ConnectionError(), reply(202, {"scenario_id": "../url"})]
        for count in (1, 2, 3):
            with self.assertRaisesRegex(RuntimeError, "POST sin confirmación"):
                bridge.run(DEMO, local_port=8080, execute=True)
            self.assertEqual(conn.request.call_count, count)

    @patch.object(bridge, "_request")
    def test_failed_status_wrong_id_input_or_result_propagates_accepted_id(self, request):
        for response in [dict(success(), scenario_id="other"), dict(success(), status="FAILED"),
                         dict(success(), parameters={"flow": True}), dict(success(), result={})]:
            request.side_effect = [{"scenario_id": SID}, response]
            with self.subTest(response=response), self.assertRaisesRegex(RuntimeError, SID):
                bridge.run(DEMO, local_port=8080, execute=True)

    @patch.object(bridge.time, "monotonic", side_effect=[1, 4])
    @patch.object(bridge, "_request", return_value={"scenario_id": SID})
    def test_wait_is_bounded(self, request, now):
        with self.assertRaisesRegex(RuntimeError, SID):
            bridge.run(DEMO, local_port=8080, timeout=2, execute=True)
        request.assert_called_once()

    @patch.object(bridge.http.client, "HTTPSConnection")
    def test_real_sigv4_with_fake_aws_clients(self, connect):
        try:
            import boto3
            from botocore.credentials import Credentials
        except ImportError:
            self.skipTest("Optional boto3 dependency")
        session = self.enterContext(patch.object(boto3, "Session")).return_value
        client = session.client.return_value
        session.get_credentials.return_value = Credentials("EXAMPLE", "dummy", "temporary")
        client.get_caller_identity.return_value = {"Account": "000000000000"}
        with self.assertRaisesRegex(ValueError, "cuenta"):
            bridge.run(DEMO, execute=True, **AWS)
        client.get_caller_identity.return_value = {"Account": AWS["expected_owner"]}
        client.get_api.return_value = {
            "ApiId": AWS["api_id"], "ProtocolType": "HTTP", "ApiEndpoint": "https://example.org",
        }
        with self.assertRaisesRegex(ValueError, "endpoint"):
            bridge.run(DEMO, execute=True, **AWS)
        connect.assert_not_called()
        client.get_api.return_value["ApiEndpoint"] = f"https://{HOST}"
        conn = connect.return_value
        conn.getresponse.side_effect = [reply(202, {"scenario_id": SID}), reply(200, success())]
        self.assertTrue(bridge.run(DEMO, execute=True, **AWS)["matched"])
        self.assertEqual(connect.call_args.args[0], HOST)
        self.assertEqual(conn.request.call_count, 2)
        for call in conn.request.call_args_list:
            headers = {k.lower(): v for k, v in call.kwargs["headers"].items()}
            self.assertIn("/us-east-1/execute-api/aws4_request", headers["authorization"])
            self.assertEqual(headers["x-amz-security-token"], "temporary")
            self.assertEqual(headers["host"], HOST)

    def test_loopback_real_reservoir(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        service = api.create_service(str(root / "scenarios.sqlite3"))
        self.addCleanup(service.executor.shutdown, wait=True)
        try:
            server = api.create_server("127.0.0.1", 0, service, root)
        except PermissionError:
            self.skipTest("Loopback socket unavailable")
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        result = bridge.run(BALANCE, local_port=server.server_port, timeout=5, execute=True)
        self.assertTrue(result["matched"])
        self.assertEqual(result["result"]["spill_m3"], 4900)
