from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from hydrosim import analytics, kafka_lab


class KafkaLabTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        self.source = folder / "on-prem.jsonl"
        self.receipt = folder / "kafka" / "receipt.json"
        self.output = folder / "result.jsonl"
        self.source.write_bytes(analytics.synthetic(1) + b"malformed\r\n{}")
        self.kafka = Mock()
        self.producer = self.kafka.KafkaProducer.return_value
        self.consumer = self.kafka.KafkaConsumer.return_value
        self.partition = self.kafka.TopicPartition.return_value
        self.messages = []

        def send(topic, key, value, partition):
            self.assertEqual((topic, partition), (kafka_lab.TOPIC, 0))
            if len(self.messages) == 1:
                # Concurrent publisher in the same partition.
                self.messages.append(SimpleNamespace(offset=18, key=b"another-run", value=b"old"))
            offset = 17 + len(self.messages)
            self.messages.append(SimpleNamespace(offset=offset, key=key, value=value))
            return Mock(get=Mock(return_value=SimpleNamespace(offset=offset)))

        self.producer.send.side_effect = send
        self.consumer.poll.return_value = {self.partition: self.messages}

    def publish(self):
        return kafka_lab.publish(self.kafka, self.source, self.receipt)

    def consume(self):
        return kafka_lab.consume(self.kafka, self.receipt, self.output)

    def test_full_replay_preserves_bytes_quality_and_interleaved_runs(self) -> None:
        first = self.publish()
        self.assertEqual(first["batch_id"], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertTrue(self.kafka.KafkaProducer.call_args.kwargs["enable_idempotence"])
        self.assertEqual(self.kafka.KafkaProducer.call_args.kwargs["acks"], "all")
        self.assertEqual(first, json.loads(self.receipt.read_text(encoding="utf-8")))
        for _ in range(2):
            self.assertEqual(self.consume(), first)
            self.assertEqual(self.output.read_bytes(), self.source.read_bytes())
            self.consumer.seek.assert_called_with(self.partition, first["first_offset"])
        self.assertFalse(self.kafka.KafkaConsumer.call_args.kwargs["enable_auto_commit"])
        self.consumer.commit.assert_not_called()
        batch = analytics.transform(self.output.read_bytes())
        self.assertEqual(batch.quality["duplicates"], 1)
        self.assertEqual(batch.quality["rejected"], 5)

    def test_failed_ack_never_publishes_a_receipt(self) -> None:
        self.producer.send.side_effect = None
        self.producer.send.return_value.get.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.publish()
        self.assertFalse(self.receipt.exists())
        self.producer.close.assert_called_once()

    def test_mismatched_digest_keeps_previous_output(self) -> None:
        self.publish()
        self.messages[-1].value = b"modified"
        self.output.write_bytes(b"previous")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.consume()
        self.assertEqual(self.output.read_bytes(), b"previous")
        self.consumer.close.assert_called_once()

    def test_stalled_stream_times_out_without_staging_a_partial_batch(self) -> None:
        self.publish()
        self.messages.pop()
        with patch.object(kafka_lab, "monotonic", side_effect=[0, 1, 100]):
            with self.assertRaises(TimeoutError):
                self.consume()
        self.assertFalse(self.output.exists())

    def test_malformed_receipt_and_oversize_batch_fail_before_network_access(self) -> None:
        self.receipt.parent.mkdir()
        self.receipt.write_bytes(b'{"records":-1}')
        with self.assertRaises(ValueError):
            self.consume()
        self.source.write_bytes(b"\n" * (analytics.MAX_ROWS + 1))
        with self.assertRaises(ValueError):
            self.publish()
        self.kafka.KafkaProducer.assert_not_called()
        self.kafka.KafkaConsumer.assert_not_called()


@unittest.skipUnless(os.getenv("HYDROSIM_TEST_KAFKA") == "1", "optional local Kafka integration")
class KafkaIntegrationTests(unittest.TestCase):
    def test_replay_matches_direct_analytics(self) -> None:
        import kafka

        raw = analytics.synthetic()
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "raw.jsonl"
            receipt = Path(folder) / "receipt.json"
            output = Path(folder) / "replayed.jsonl"
            source.write_bytes(raw)
            expected = kafka_lab.publish(kafka, source, receipt)
            for _ in range(2):
                self.assertEqual(kafka_lab.consume(kafka, receipt, output), expected)
                self.assertEqual(output.read_bytes(), raw)
                self.assertEqual(
                    analytics.transform(output.read_bytes()).report(),
                    analytics.transform(raw).report(),
                )


if __name__ == "__main__":
    unittest.main()
