"""Verify restart and confidentiality boundaries of the built-in delivery handler."""

import asyncio
import os
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from dataclasses import replace
from functools import wraps
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agent_ifc import Document, Job, JobSpec, Plan, Readers, Route, Runtime, Value
from agent_ifc.adapters import AdapterError, JobState, SQLiteWorkflow, deliver_input

PUBLIC = Readers.all()
STAFF = Readers.of("staff")
COPY = JobSpec("release", "tick", ("notice",), "copy", "news", "calendar", max_inferences=0)
PLAN = Plan((COPY,))


@wraps(deliver_input)
async def _wrapper(job: Job) -> None:
    await deliver_input(job)


async def _ordinary(job: Job) -> None:
    await job.dispatch(job.input("bulletin"))


def _app(handler=deliver_input, *, trigger=PUBLIC, source=PUBLIC) -> Runtime:
    return Runtime(
        sources={
            "tick": Document("tick", "1", trigger),
            "notice": Document("Calendar", "1", source),
            "bulletin": Document("Opening hours", "1", PUBLIC),
        },
        routes={"news": Route(PUBLIC)},
        handlers={"copy": handler, "ordinary": _ordinary},
    )


class FixedRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.path = Path(self.enterContext(TemporaryDirectory())) / "fixed.db"

    async def test_precommit_restart_rechecks_live_rights_and_keeps_denial(self) -> None:
        script = Path(__file__).resolve()
        child = await asyncio.to_thread(
            subprocess.run, [sys.executable, "-B", str(script), "--interrupt", str(self.path)],
            env={**os.environ, "PYTHONPATH": str(script.parents[1] / "src")},
            capture_output=True, timeout=30, check=False,
        )
        self.assertEqual(child.returncode, 47, child.stderr)
        store = SQLiteWorkflow(self.path, domain="tenant")
        pending = store.inspect("daily")
        self.assertEqual(pending.jobs[0].state, JobState.PENDING)
        self.assertEqual(pending.receipts, ())
        app = _app()
        app.set_rights("notice", "1", STAFF)
        denied = await store.resume(app, PLAN, key="daily", revision="r1")
        self.assertEqual(denied.jobs[0].state, JobState.DENIED)
        self.assertEqual(denied.receipts, ())
        app.set_rights("notice", "1", PUBLIC)
        again = await store.resume(app, PLAN, key="daily", revision="r1")
        self.assertEqual(again, denied)

    async def test_wrapper_cannot_change_recovery_semantics_in_either_direction(self) -> None:
        store = SQLiteWorkflow(self.path, domain="tenant")
        for key, original, substitute in (
            ("fixed", deliver_input, _wrapper), ("ordinary", _wrapper, deliver_input),
        ):
            with self.subTest(key=key):
                first = await store.start(_app(original), PLAN, key=key, revision="r1")
                self.assertTrue(first.ok)
                with self.assertRaises(AdapterError):
                    await store.resume(_app(substitute), PLAN, key=key, revision="r1")
                self.assertEqual(store.inspect(key), first)

    async def test_invalid_fixed_jobs_cannot_reserve_the_key(self) -> None:
        store = SQLiteWorkflow(self.path, domain="tenant")
        for invalid in (
            replace(COPY, inputs=()), replace(COPY, inputs=("notice", "bulletin")),
            replace(COPY, max_inferences=None), replace(COPY, max_inferences=1),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                await store.start(_app(), Plan((invalid,)), key="daily", revision="r1")
        report = await store.start(_app(), PLAN, key="daily", revision="r1")
        self.assertTrue(report.ok)
        self.assertEqual(report.jobs[0].state, JobState.DELIVERED)

    async def test_overlapping_calls_observe_one_result(self) -> None:
        store = SQLiteWorkflow(self.path, domain="tenant")
        other = SQLiteWorkflow(self.path, domain="tenant")
        for key, label in (("permit", PUBLIC), ("deny", STAFF)):
            with self.subTest(key=key):
                initial, resumed = await asyncio.gather(
                    store.start(_app(source=label), PLAN, key=key, revision="r1"),
                    other.resume(_app(source=label), PLAN, key=key, revision="r1"),
                )
                self.assertEqual(initial, resumed)
                self.assertEqual(len(initial.receipts), int(label == PUBLIC))
                self.assertEqual(store.inspect(key), initial)

    async def test_insert_failure_rolls_back_fixed_state_and_can_be_rechecked(self) -> None:
        store = SQLiteWorkflow(self.path, domain="tenant")
        original = await store.start(_app(), PLAN, key="first", revision="r1")
        # Force the receipt uniqueness check to fail after the late permit.
        with patch("agent_ifc.adapters.workflow.uuid4") as generate_id:
            generate_id.return_value.hex = original.receipts[0].receipt_id
            with self.assertRaises(AdapterError):
                await store.start(_app(), PLAN, key="second", revision="r1")
        pending = store.inspect("second")
        self.assertEqual(pending.jobs[0].state, JobState.PENDING)
        self.assertEqual(pending.receipts, ())
        self.assertEqual(store.inspect("first"), original)
        app = _app()
        app.set_rights("notice", "1", STAFF)
        self.assertEqual(
            (await store.resume(app, PLAN, key="second", revision="r1")).jobs[0].state,
            JobState.DENIED,
        )

    async def test_lost_receipt_is_an_error_and_never_licenses_a_new_delivery(self) -> None:
        store = SQLiteWorkflow(self.path, domain="tenant")
        await store.start(_app(), PLAN, key="daily", revision="r1")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM deliveries")
        with self.assertRaises(AdapterError):
            await store.resume(_app(), PLAN, key="daily", revision="r1")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM deliveries").fetchone(), (0,))

    async def test_fixed_checks_trigger_and_source_independently_of_ordinary_job(self) -> None:
        store = SQLiteWorkflow(self.path, domain="tenant")
        ordinary = JobSpec(
            "publish", "bulletin", ("bulletin",), "ordinary", "news", "desk", max_inferences=0,
        )
        for key, app, expected in (
            ("trigger", _app(trigger=STAFF), JobState.DENIED),
            ("unknown", _app(source=None), JobState.UNKNOWN),
            ("source", _app(source=STAFF), JobState.DENIED),
        ):
            with self.subTest(key=key):
                result = await store.start(app, Plan((COPY, ordinary)), key=key, revision="r1")
                fixed, other = result.jobs
                self.assertEqual(fixed.state, expected)
                self.assertIsNone(fixed.receipt)
                self.assertEqual(other.state, JobState.DELIVERED)
                self.assertEqual([r.operation_id for r in result.receipts], ["publish"])


if __name__ == "__main__" and sys.argv[1:2] == ["--interrupt"]:
    async def interrupt(job: Job, value: Value) -> None:
        os._exit(47)

    workflow = SQLiteWorkflow(Path(sys.argv[2]), domain="tenant")
    with patch.object(Job, "dispatch", interrupt):
        asyncio.run(workflow.start(_app(), PLAN, key="daily", revision="r1"))
