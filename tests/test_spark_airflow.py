"""Parse the real DAG and run task callables against mocked AWS clients."""
import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from hydrosim.analytics import synthetic, transform


@unittest.skipUnless(os.getenv("HYDROSIM_TEST_AIRFLOW") == "1", "optional Airflow integration")
class DagTests(unittest.TestCase):
    def setUp(self):
        from dags import hydrosim_glue

        self.dag = hydrosim_glue.dag
        self.report = transform(synthetic(1)).report()
        params = {
            "bucket": "lab-bucket", "job_name": "lab-glue",
            "batch_id": self.report["batch_id"], "gold_sha256": self.report["gold_sha256"],
        }
        self.enterContext(patch.object(hydrosim_glue, "get_current_context", return_value={"params": params}))
        self.glue = Mock()
        self.s3 = Mock()
        clients = {"glue": self.glue, "s3": self.s3}
        self.enterContext(patch("boto3.client", side_effect=lambda name, **kw: clients[name]))
        self.glue.get_job.return_value = {"Job": {"NonOverridableArguments": {"--bucket": "lab-bucket"}}}
        self.glue.start_job_run.return_value = {"JobRunId": "jr-1"}

    def test_graph_and_reconciliation(self):
        self.assertEqual(self.dag.task_ids, ["start_glue", "wait_for_glue", "verify_output"])
        self.assertEqual(self.dag.get_task("wait_for_glue").downstream_task_ids, {"verify_output"})
        attempt = self.dag.get_task("start_glue").python_callable()
        self.glue.start_job_run.assert_called_once_with(
            JobName="lab-glue",
            Arguments={"--batch_id": self.report["batch_id"], "--request_id": attempt["request_id"]},
        )
        poll = self.dag.get_task("wait_for_glue").python_callable
        self.glue.get_job_run.side_effect = [
            {"JobRun": {"JobRunState": state}} for state in ["RUNNING", "SUCCEEDED", "TIMEOUT"]
        ]
        self.assertFalse(poll(attempt).is_done)
        result = poll(attempt)
        self.assertEqual(result.xcom_value, attempt["request_id"])
        with self.assertRaisesRegex(RuntimeError, "TIMEOUT"):
            poll(attempt)

        verify = self.dag.get_task("verify_output").python_callable
        report = dict(self.report, run_id=attempt["request_id"])
        self.s3.get_object.side_effect = [
            {"Body": io.BytesIO(json.dumps(data).encode())}
            for data in [report, dict(report, run_id="old"), dict(report, gold_sha256="bad")]
        ]
        self.assertEqual(verify(result.xcom_value), f"analytics/reports/{report['batch_id']}.json")
        for message in ["Stale", "digest"]:
            with self.assertRaisesRegex(ValueError, message):
                verify(result.xcom_value)

    def test_wrong_bucket_does_not_start_job(self):
        self.glue.get_job.return_value = {"Job": {"NonOverridableArguments": {"--bucket": "other"}}}
        with self.assertRaisesRegex(ValueError, "Bucket"):
            self.dag.get_task("start_glue").python_callable()
        self.glue.start_job_run.assert_not_called()
