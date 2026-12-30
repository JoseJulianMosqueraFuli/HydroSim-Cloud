"""Run one required integration suite. Missing or skipped tests must fail CI."""
from __future__ import annotations

import argparse
import os
import sys
import unittest
from pathlib import Path


SUITES = {
    "kafka": ("HYDROSIM_TEST_KAFKA", "test_kafka_lab.KafkaIntegrationTests"),
    "spark": ("HYDROSIM_TEST_SPARK", "test_spark.SparkParityTests"),
    "airflow": ("HYDROSIM_TEST_AIRFLOW", "test_spark_airflow.DagTests"),
    "serverless": (
        "HYDROSIM_TEST_SERVERLESS",
        "test_serverless.WorkflowTests.test_load_real_operator_and_start_existing_job_with_fake_client",
    ),
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=SUITES)
    flag, target = SUITES[parser.parse_args().suite]
    # skipUnless evaluates the flag when the test module is first imported.
    os.environ[flag] = "1"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    suite = unittest.defaultTestLoader.loadTestsFromName(target)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.testsRun or result.skipped:
        print(f"{target}: integration coverage is missing or skipped.", file=sys.stderr)
        return 1
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
