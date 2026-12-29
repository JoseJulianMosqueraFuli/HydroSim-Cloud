import argparse
import base64
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from hydrosim import cloud_run
from hydrosim.analytics import synthetic, transform
from workflows.serverless import render


class CloudRunTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.raw = synthetic(1)
        self.batch = transform(self.raw)
        self.request_id = "b" * 32
        self.owner = "111122223333"
        self.args = argparse.Namespace(
            input=root / "events.jsonl", output=root / "result.json", previous_report=root / "small.json",
            job_name="lab-telemetry-dev", bucket="lab-artifacts", route="serverless",
            expected_owner=self.owner, region="us-east-1", execute=True, timeout=20,
            workflow_arn=f"arn:aws:airflow-serverless:us-east-1:{self.owner}:workflow/hydrosim-abcdef1234",
            workflow_version="c" * 32, small_name="lab-small-test", request_id=self.request_id,
        )
        self.args.input.write_bytes(self.raw)
        self.args.previous_report.write_text(json.dumps(dict(self.batch.report(), run_id="a" * 32)))
        self.report = dict(self.batch.report(), run_id=self.request_id)
        self.sdk, self.config = Mock(), Mock()
        self.sts, self.s3, self.glue, self.mwaa, self.wf = [Mock() for _ in range(5)]
        clients = {"sts": self.sts, "s3": self.s3, "glue": self.glue, "mwaa": self.mwaa,
                   "mwaa-serverless": self.wf}
        self.sdk.client.side_effect = lambda service, **kwargs: clients[service]
        self.enterContext(patch.dict(sys.modules, {
            "boto3": self.sdk, "botocore": Mock(),
            "botocore.config": Mock(Config=self.config),
            "botocore.exceptions": Mock(BotoCoreError=ConnectionError, ClientError=PermissionError),
        }))
        self.sts.get_caller_identity.return_value = {"Account": self.owner}
        self.s3.head_object.return_value = {
            "ContentLength": len(self.raw),
            "ChecksumSHA256": base64.b64encode(bytes.fromhex(self.batch.batch_id)).decode(),
        }
        self.yaml = render(self.args.job_name, self.batch.batch_id, self.request_id).encode()

        def download(Key, Bucket, ExpectedBucketOwner, **kwargs):
            self.assertEqual((Bucket, ExpectedBucketOwner), (self.args.bucket, self.owner))
            if Key.endswith(".yaml"):
                self.assertEqual(kwargs["VersionId"], "v1")
                content = self.yaml
            else:
                self.assertEqual(Key, f"analytics/reports/{self.batch.batch_id}.json")
                content = json.dumps(self.report).encode()
            return {"Body": io.BytesIO(content), "ContentLength": len(content)}

        self.s3.get_object.side_effect = download
        self.glue.get_job.return_value = {"Job": {
            "NonOverridableArguments": {"--bucket": self.args.bucket},
            "Command": {"ScriptLocation": f"s3://{self.args.bucket}/analytics/jobs/telemetry.py"},
            "ExecutionProperty": {"MaxConcurrentRuns": 1}, "MaxRetries": 0,
            "Timeout": 15, "NumberOfWorkers": 2, "WorkerType": "G.1X",
        }}
        self.completed = {"Id": "jr-id", "JobRunState": "SUCCEEDED",
                          "Arguments": {"--request_id": self.request_id, "--batch_id": self.batch.batch_id}}
        self.glue.get_job_runs.side_effect = [{"JobRuns": []}, {"JobRuns": [self.completed]}]
        self.glue.start_job_run.return_value = {"JobRunId": "jr-id"}
        self.glue.get_job_run.return_value = {"JobRun": self.completed}
        self.mwaa.list_environments.return_value = {"Environments": []}
        self.wf.get_workflow.return_value = {
            "WorkflowStatus": "READY", "WorkflowVersion": self.args.workflow_version,
            "DefinitionS3Location": {"Bucket": self.args.bucket, "VersionId": "v1",
                                     "ObjectKey": "labs/serverless/test/workflow.yaml"},
        }
        self.wf.list_workflow_runs.return_value = {"WorkflowRuns": []}
        self.wf.start_workflow_run.return_value = {"RunId": "wf-id"}
        self.wf.get_workflow_run.return_value = {"RunDetail": {"RunState": "SUCCESS"}}

    def test_dry_run_both_routes_are_offline(self):
        self.args.execute = False
        for route in ("serverless", "glue"):
            self.args.route = route
            result = cloud_run.run(self.args)
            self.assertTrue(result["dry_run"])
            self.assertEqual(result["expected"], self.batch.report())
            self.assertFalse(Path(result["attempt_log"]).exists())
        self.sdk.client.assert_not_called()

    def test_direct_glue_matches_and_preserves_evidence(self):
        self.args.route = "glue"
        with patch.object(cloud_run, "uuid4", return_value=Mock(hex=self.request_id)):
            result = cloud_run.run(self.args)
        self.assertTrue(result["matched"])
        self.assertEqual(json.loads(self.args.output.read_bytes()), self.report)
        self.glue.start_job_run.assert_called_once_with(
            JobName=self.args.job_name, Arguments=self.completed["Arguments"])
        self.assertEqual(self.config.call_args.kwargs["retries"]["total_max_attempts"], 1)
        with self.assertRaisesRegex(ValueError, "evidencia"):
            cloud_run.run(self.args)
        self.assertEqual(self.glue.start_job_run.call_count, 1)

    def test_serverless_polls_then_checks_glue_and_both_reports(self):
        self.wf.get_workflow_run.side_effect = [
            {"RunDetail": {"RunState": state}} for state in ("RUNNING", "SUCCESS")
        ]
        with patch.object(cloud_run.time, "sleep") as sleep:
            result = cloud_run.run(self.args)
        sleep.assert_called_once()
        self.assertEqual(result["matched_runs"], ["a" * 32, self.request_id])
        self.wf.start_workflow_run.assert_called_once_with(
            WorkflowArn=self.args.workflow_arn, WorkflowVersion=self.args.workflow_version,
            ClientToken=f"start-{self.request_id}",
        )
        self.glue.start_job_run.assert_not_called()
        self.assertEqual((result["remote_id"], result["glue_run_id"]), ("wf-id", "jr-id"))

    def test_refuses_small_on_later_page_or_failed_discovery(self):
        self.mwaa.list_environments.side_effect = [
            {"Environments": [], "NextToken": "next"}, {"Environments": [self.args.small_name]},
            PermissionError(),
        ]
        with self.assertRaisesRegex(ValueError, "Small"):
            cloud_run.run(self.args)
        with self.assertRaises(RuntimeError):
            cloud_run.run(self.args)
        self.wf.start_workflow_run.assert_not_called()

    def test_wrong_identity_checksum_and_yaml_block_before_start(self):
        self.sts.get_caller_identity.return_value = {"Account": "bad"}
        with self.assertRaisesRegex(ValueError, "cuenta"):
            cloud_run.run(self.args)
        self.sts.get_caller_identity.return_value = {"Account": self.owner}
        self.yaml = b"stale"
        with self.assertRaisesRegex(ValueError, "definición"):
            cloud_run.run(self.args)
        self.s3.head_object.return_value = {"ChecksumSHA256": "wrong"}
        with self.assertRaisesRegex(ValueError, "origen"):
            cloud_run.run(self.args)
        self.wf.start_workflow_run.assert_not_called()

    def test_busy_glue_and_already_used_attempt_block(self):
        self.glue.get_job_runs.side_effect = [
            {"JobRuns": [], "NextToken": "next"}, {"JobRuns": [{"JobRunState": "WAITING"}]},
            {"JobRuns": [self.completed]},
        ]
        for reason in ("pendiente", "ya se usó"):
            with self.assertRaisesRegex(ValueError, reason):
                cloud_run.run(self.args)
        self.wf.start_workflow_run.assert_not_called()

    def test_stale_success_is_never_saved(self):
        self.report["run_id"] = "wrong"
        with self.assertRaisesRegex(ValueError, "esperado"):
            cloud_run.run(self.args)
        self.assertFalse(self.args.output.exists())

    def test_timeout_keeps_attempt_without_relaunch_or_stop(self):
        self.wf.get_workflow_run.return_value = {"RunDetail": {"RunState": "RUNNING"}}
        with patch.object(cloud_run.time, "monotonic", side_effect=[0, 21]):
            with self.assertRaises(TimeoutError):
                cloud_run.run(self.args)
        self.assertFalse(self.args.output.exists())
        with self.assertRaisesRegex(ValueError, "evidencia"):
            cloud_run.run(self.args)
        self.wf.start_workflow_run.assert_called_once()
        self.wf.stop_workflow_run.assert_not_called()
        self.glue.batch_stop_job_run.assert_not_called()

    def test_workflow_success_does_not_override_failed_glue(self):
        self.completed["JobRunState"] = "FAILED"
        with self.assertRaisesRegex(ValueError, "Glue"):
            cloud_run.run(self.args)
        self.assertFalse(self.args.output.exists())

    def test_prior_workflow_execution_or_missing_version_block_start(self):
        self.wf.list_workflow_runs.return_value = {"WorkflowRuns": [{"RunId": "old"}]}
        with self.assertRaisesRegex(ValueError, "historial"):
            cloud_run.run(self.args)
        self.wf.get_workflow.return_value["DefinitionS3Location"].pop("VersionId")
        with self.assertRaisesRegex(ValueError, "versionado"):
            cloud_run.run(self.args)
        self.wf.start_workflow_run.assert_not_called()

    def test_lost_start_response_keeps_correlation_id_without_retry(self):
        self.args.route = "glue"
        self.glue.start_job_run.side_effect = ConnectionError()
        with self.assertRaises(RuntimeError):
            cloud_run.run(self.args)
        (receipt,) = self.args.output.parent.glob("*.attempt.jsonl")
        request_id = self.glue.start_job_run.call_args.kwargs["Arguments"]["--request_id"]
        self.assertEqual(json.loads(receipt.read_bytes())["request_id"], request_id)
        with self.assertRaisesRegex(ValueError, "evidencia"):
            cloud_run.run(self.args)
        self.glue.start_job_run.assert_called_once()
