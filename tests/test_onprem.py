import os
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from hydrosim import analytics, onprem


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_quality_incidents_have_stable_slots_after_appending(self):
        slots = dict(onprem._slots(14))
        more = dict(onprem._slots(15))
        self.assertEqual(len(more) - len(slots), 48)
        self.assertTrue(slots.items() <= more.items())
        self.assertEqual(b"".join(more[i] for i in sorted(more)), analytics.synthetic(15))

    def test_retry_after_interruption_never_skips_a_row(self):
        source = analytics.synthetic(1)
        rows = list(enumerate(source.splitlines(keepends=True), 1))
        cursor = Mock()
        counts = [("test-origin", len(rows), len(rows))]
        cursor.fetchall.side_effect = [counts, rows[:30], OSError("cut"), counts, rows[30:], counts]
        with patch.object(onprem, "_session", return_value=nullcontext(cursor)):
            with self.assertRaises(OSError):
                onprem.export(None, self.root, chunk_size=30)
            result = onprem.export(None, self.root, chunk_size=40)
            self.assertEqual(result["rows"], len(rows) - 30)
            self.assertEqual(onprem.export(None, self.root)["outputs"], [])
        parts = sorted(Path(result["folder"]).glob("*.jsonl"))
        self.assertEqual(b"".join(p.read_bytes() for p in parts), source)
        parts[0].write_bytes(b"corrupt\n")
        with self.assertRaisesRegex(ValueError, "alterado"):
            onprem._checkpoint(parts[0].parent)
        parts[0].unlink()
        with self.assertRaisesRegex(ValueError, "incompleta"):
            onprem._checkpoint(parts[0].parent)

    def test_failed_file_write_preserves_last_snapshot(self):
        target = self.root / "events.jsonl"
        target.write_bytes(b"original")
        with patch.object(onprem.os, "fsync", side_effect=OSError):
            with self.assertRaises(OSError):
                onprem._publish(target, b"replacement")
        self.assertEqual(target.read_bytes(), b"original")

    @unittest.skipUnless(os.getenv("HYDROSIM_TEST_POSTGRES") == "1", "optional PostgreSQL integration")
    def test_postgres_snapshot_incremental_and_replay(self):
        with onprem.connect() as db:
            db.execute("""
                CREATE TEMPORARY TABLE hydrosim_telemetry (
                    seq integer PRIMARY KEY, slot integer UNIQUE, origin uuid, payload bytea
                )
            """)
            self.assertEqual(onprem.seed(db, 14)["inserted"], 676)
            self.assertEqual(onprem.seed(db, 14)["inserted"], 0)
            self.assertEqual(onprem.export(db, self.root)["rows"], 676)
            self.assertEqual(onprem.export(db, self.root)["rows"], 0)
            self.assertEqual(onprem.seed(db, 15)["inserted"], 48)
            with self.assertRaises(ValueError):
                onprem.seed(db, 14)
            self.assertEqual(onprem.export(db, self.root)["rows"], 48)
            result = onprem.export(db, self.root, full=True)
            self.assertEqual(Path(result["output"]).read_bytes(), analytics.synthetic(15))
