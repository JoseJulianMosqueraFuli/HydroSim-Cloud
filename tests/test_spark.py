from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from hydrosim import analytics
from jobs import telemetry


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.batch = analytics.transform(analytics.synthetic(1))
        self.s3 = Mock()
        self.head = {
            "ChecksumSHA256": base64.b64encode(bytes.fromhex(self.batch.batch_id)).decode(),
            "VersionId": "v1",
        }
        self.s3.head_object.return_value = self.head

    def publish(self):
        telemetry.publish(None, self.s3, "lab-bucket", self.batch.batch_id, "attempt-1")

    def test_rejects_invalid_key_and_wrong_checksum_before_write(self):
        with self.assertRaises(ValueError):
            telemetry.publish(None, self.s3, "lab-bucket", "../output", "attempt-1")
        self.s3.head_object.assert_not_called()
        self.s3.head_object.return_value = {}
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.publish()
        self.s3.delete_object.assert_not_called()
        self.s3.put_object.assert_not_called()

    @patch.object(telemetry, "transform")
    def test_publication_after_success_only(self, transform):
        transform.return_value = self.batch.report()
        self.publish()
        report = self.s3.put_object.call_args.kwargs
        self.assertEqual(report["Key"], f"analytics/reports/{self.batch.batch_id}.json")
        self.assertEqual(json.loads(report["Body"]), dict(self.batch.report(), run_id="attempt-1"))
        self.s3.delete_object.assert_called_once_with(Bucket="lab-bucket", Key=report["Key"])

    @patch.object(telemetry, "transform")
    def test_failed_or_unstable_load_does_not_publish_a_report(self, transform):
        transform.side_effect = RuntimeError("Parquet write failed")
        with self.assertRaisesRegex(RuntimeError, "Parquet"):
            self.publish()
        self.s3.delete_object.assert_called_once()
        transform.side_effect = None
        self.s3.head_object.side_effect = [self.head, {"VersionId": "v2"}]
        with self.assertRaisesRegex(RuntimeError, "version"):
            self.publish()
        self.s3.put_object.assert_not_called()


@unittest.skipUnless(os.getenv("HYDROSIM_TEST_SPARK") == "1", "optional local Spark integration")
class SparkParityTests(unittest.TestCase):
    def test_parquet_matches_local_even_with_conflicts_and_rounding_ties(self):
        from pyspark.sql import SparkSession

        spark = (
            SparkSession.builder.master("local[2]")
            .config("spark.ui.enabled", "false")
            .config("spark.sql.shuffle.partitions", 2)
            .getOrCreate()
        )
        self.addCleanup(spark.stop)
        data = analytics.synthetic(2)
        first = json.loads(data.splitlines()[0])
        extra = analytics.jsonl([
            dict(first, event_id="collision"),  # third copy is also quarantined
            dict(first, event_id="x", station_id="st-03", flow_rate_cms=-0.0),
            dict(first, event_id="y", station_id="st-03", flow_rate_cms=0.001),
        ])
        for raw in (analytics.synthetic(), data + extra + b"bad\n", b"{}\n"):
            with self.subTest(size=len(raw)), tempfile.TemporaryDirectory() as directory:
                expected = analytics.transform(raw)
                path = Path(directory) / "events.jsonl"
                path.write_bytes(raw)
                report = telemetry.transform(spark, str(path), directory, expected.batch_id)
                self.assertEqual(report, expected.report())
                for layer, order in (("silver", "event_id"), ("quarantine", "line")):
                    frame = spark.read.parquet(f"{directory}/{layer}/{expected.batch_id}")
                    rows = [r.asDict() for r in frame.orderBy(order).collect()]
                    self.assertEqual(rows, sorted(getattr(expected, layer), key=lambda r: r[order]))
