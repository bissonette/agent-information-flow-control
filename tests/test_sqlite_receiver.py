"""Persistence, final authorization and recovery for the local mailbox."""

import asyncio
import os
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from agent_ifc import Delivery, Document, Job, JobSpec, Plan, Readers, Route, Runtime
from agent_ifc.adapters import AdapterError, SQLiteReceiver


class SQLiteReceiverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(self.enterContext(TemporaryDirectory())) / "почта #1%.db"
        self.effect = Delivery(
            "run", "op", "attempt", "internal", Readers.of("Аня", "ALL", "*"), "雪\x00'\n🎯"
        )

    def test_round_trip_preserves_order_unicode_and_universal_audience(self) -> None:
        receiver = SQLiteReceiver(self.path)
        public = replace(self.effect, operation_id="another", audience=Readers.all())
        for item in (self.effect, public, replace(self.effect, run_id="run2")):
            receiver.accept(item, lambda: True)
        reopened = SQLiteReceiver(self.path)
        records = reopened.records("run")
        self.assertEqual([d for d, _ in records], [self.effect, public])
        self.assertNotEqual(records[0][1].receipt_id, records[1][1].receipt_id)
        self.assertEqual(receiver.records("run"), records)
        self.assertEqual(len(reopened.records("run2")), 1)
        self.assertEqual(reopened.records("missing"), ())

    def test_persistence_beyond_process_exit(self) -> None:
        writer = """
import os
import sys
from pathlib import Path
from agent_ifc import Delivery, Readers
from agent_ifc.adapters import SQLiteReceiver
receiver = SQLiteReceiver(Path(sys.argv[1]))
receiver.accept(Delivery("run", "op", "a", "news", Readers.all(), "body"), lambda: True)
os._exit(17)
"""
        child = subprocess.run(
            [sys.executable, "-B", "-c", writer, str(self.path)],
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(child.returncode, 17, child.stderr)
        reopened = SQLiteReceiver(self.path)
        (run_id,) = reopened.run_ids()
        ((effect, receipt),) = reopened.records(run_id)
        self.assertEqual(receipt.attempt_id, effect.attempt_id)
        self.assertEqual(receipt.operation_id, "op")
        self.assertTrue(receipt.receipt_id)
        self.assertEqual(effect.text, "body")

    def test_run_ids_only_lists_committed_runs_in_first_receipt_order(self) -> None:
        receiver = SQLiteReceiver(self.path)
        receiver.accept(replace(self.effect, run_id="denied"), lambda: False)
        self.assertEqual(receiver.run_ids(), ())
        receiver.accept(replace(self.effect, run_id="z"), lambda: True)
        receiver.accept(replace(self.effect, run_id="a"), lambda: True)
        receiver.accept(replace(self.effect, run_id="z", operation_id="second"), lambda: True)
        with self.assertRaises(AdapterError):
            receiver.accept(self.effect, Mock(side_effect=RuntimeError))
        self.assertEqual(SQLiteReceiver(self.path).run_ids(), ("z", "a"))
        self.assertEqual(SQLiteReceiver(self.path.with_name("another.db")).run_ids(), ())

    def test_repeated_operation_rejected_before_authorization(self) -> None:
        receiver = SQLiteReceiver(self.path)
        receiver.accept(self.effect, lambda: True)
        gate = Mock(return_value=True)
        with self.assertRaises(ValueError):
            SQLiteReceiver(self.path).accept(replace(self.effect, attempt_id="retry"), gate)
        gate.assert_not_called()
        self.assertEqual([d for d, _ in receiver.records("run")], [self.effect])

    def test_permit_runs_inside_write_lock_and_denial_records_nothing(self) -> None:
        receiver = SQLiteReceiver(self.path)

        def deny() -> bool:
            with closing(sqlite3.connect(self.path, timeout=0)) as other:
                with self.assertRaises(sqlite3.OperationalError):
                    other.execute("BEGIN IMMEDIATE")
            return False

        gate = Mock(side_effect=deny)
        receiver.accept(self.effect, gate)
        gate.assert_called_once_with()
        self.assertEqual(receiver.records("run"), ())

    def test_permit_exception_rolls_back_without_echoing_data(self) -> None:
        receiver = SQLiteReceiver(self.path)
        with self.assertRaises(AdapterError) as error:
            receiver.accept(self.effect, Mock(side_effect=RuntimeError(self.effect.text)))
        self.assertNotIn(self.effect.text, str(error.exception))
        self.assertIsNone(error.exception.__context__)
        self.assertEqual(receiver.records("run"), ())

    def test_locked_mailbox_never_consumes_the_permit(self) -> None:
        receiver = SQLiteReceiver(self.path)
        gate = Mock(return_value=True)
        with closing(sqlite3.connect(self.path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            with self.assertRaises(AdapterError):
                receiver.accept(self.effect, gate)
        gate.assert_not_called()
        self.assertEqual(receiver.run_ids(), ())

    def test_failed_insert_leaves_neither_delivery_nor_receipt(self) -> None:
        receiver = SQLiteReceiver(self.path)
        with patch("agent_ifc.adapters.sqlite.uuid4") as generate_id:
            generate_id.return_value.hex = "same"
            receiver.accept(self.effect, lambda: True)
            gate = Mock(return_value=True)
            with self.assertRaises(AdapterError):
                receiver.accept(replace(self.effect, operation_id="other"), gate)
            gate.assert_called_once_with()
        self.assertEqual([d for d, _ in receiver.records("run")], [self.effect])

    def test_unrelated_or_corrupt_existing_file_remains_byte_identical(self) -> None:
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE unrelated (data TEXT)")
        for content in (self.path.read_bytes(), b"private corruption", b""):
            with self.subTest(length=len(content)):
                self.path.write_bytes(content)
                with self.assertRaises(AdapterError):
                    SQLiteReceiver(self.path)
                self.assertEqual(self.path.read_bytes(), content)

    def test_changed_schema_disallows_writes_before_permit(self) -> None:
        receiver = SQLiteReceiver(self.path)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE unexpected (body TEXT)")
        before = self.path.read_bytes()
        gate = Mock(return_value=True)
        with self.assertRaises(AdapterError):
            receiver.accept(self.effect, gate)
        gate.assert_not_called()
        self.assertEqual(self.path.read_bytes(), before)

    def test_malformed_audience_does_not_become_public_or_expose_raw_data(self) -> None:
        receiver = SQLiteReceiver(self.path)
        receiver.accept(self.effect, lambda: True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE deliveries SET audience = ?", ("private corruption",))
        with self.assertRaises(AdapterError) as error:
            receiver.records("run")
        self.assertNotIn("private", str(error.exception))
        self.assertIsNone(error.exception.__context__)

    def test_runtime_accepts_and_reconciles_the_stored_receipt(self) -> None:
        async def handler(job: Job) -> None:
            await job.dispatch(job.input("notice"))

        runtime = Runtime(
            {"notice": Document("hello", "v1", Readers.all())},
            {"news": Route(Readers.all())},
            {"send": handler},
            receiver=SQLiteReceiver(self.path),
        )
        result = asyncio.run(runtime.run(Plan((JobSpec("op", "notice", (), "send", "news", "x"),))))
        self.assertTrue(result.ok)
        self.assertEqual(
            SQLiteReceiver(self.path).records(result.run_id),
            ((result.deliveries[0], result.receipts[0]),),
        )
