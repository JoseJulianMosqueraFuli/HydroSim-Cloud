from __future__ import annotations

import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, PropertyMock, patch

from workflows.serverless import render

JOB = "hydrosim-cloud-telemetry-dev"
BATCH = "1" * 64
REQUEST = "2" * 32


class WorkflowTests(unittest.TestCase):
    def test_single_manual_task_with_fixed_attempt(self):
        body = render(JOB, BATCH, REQUEST)
        self.assertEqual(body.count("operator:"), 1)
        self.assertIn("schedule: null", body)
        self.assertIn("retries: 0", body)
        self.assertIn("wait_for_completion: true", body)
        self.assertIn("update_config: false", body)
        self.assertIn(f'job_name: "{JOB}"', body)
        self.assertIn(f'"--batch_id": "{BATCH}"', body)
        self.assertIn(f'"--request_id": "{REQUEST}"', body)
        self.assertNotIn("${", body)

    def test_generates_a_new_attempt_by_default(self):
        first = render(JOB, BATCH)
        self.assertRegex(first, r'"--request_id": "[a-f0-9]{32}"')
        self.assertNotEqual(first, render(JOB, BATCH))

    def test_rejects_extra_yaml_and_invalid_ids(self):
        for args in [
            ('job"\n  schedule: daily', BATCH, REQUEST),
            ("{{ params.job }}", BATCH, REQUEST),
            (JOB, "a" * 63, REQUEST),
            (JOB, BATCH, ""),
            (JOB, BATCH, REQUEST + "\n"),
        ]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                render(*args)

    @unittest.skipUnless(os.getenv("HYDROSIM_TEST_SERVERLESS") == "1", "optional DAG Factory integration")
    def test_load_real_operator_and_start_existing_job_with_fake_client(self):
        from airflow.providers.amazon.aws.hooks.glue import GlueJobHook
        from airflow.providers.amazon.aws.operators.glue import GlueJobOperator
        from dagfactory import load_yaml_dags

        dags = {}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hydrosim.yaml"
            path.write_text(render(JOB, BATCH, REQUEST), encoding="utf-8")
            load_yaml_dags(dags, config_filepath=str(path), defaults_config_path=directory)
        dag = dags["hydrosim_glue"]
        self.assertIsNone(dag.schedule)
        (task,) = dag.tasks
        self.assertIsInstance(task, GlueJobOperator)
        self.assertEqual(task.execution_timeout, timedelta(minutes=20))
        self.assertEqual(task.retries, 0)
        self.assertTrue(task.wait_for_completion)
        self.assertTrue(task.stop_job_run_on_kill)
        client = Mock()
        with patch.object(GlueJobHook, "conn", new_callable=PropertyMock, return_value=client):
            task.hook.initialize_job(task.script_args, task.run_job_kwargs)
        client.get_job.assert_called_once_with(JobName=JOB)
        client.start_job_run.assert_called_once_with(
            JobName=JOB, Arguments={"--batch_id": BATCH, "--request_id": REQUEST},
        )
        client.update_job.assert_not_called()
        client.create_job.assert_not_called()
