"""Reopen a real SQLite workflow after abrupt death on either side of dispatch."""

import asyncio
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_ifc import Document, Job, JobSpec, Plan, Readers, Route, Runtime
from agent_ifc.adapters import JobState, SQLiteWorkflow

PLAN = Plan((
    JobSpec("review", "start", ("memo",), "review", "desk", "private", max_inferences=0),
    JobSpec("publish", "timer", ("notice",), "publish", "news", "public", max_inferences=0),
))
KEY = "schedule-1"
STAFF = Readers.of("staff")
PUBLIC = Readers.all()


def _runtime(calls: list[str], crash: str | None = None) -> Runtime:
    async def review(job: Job) -> None:
        calls.append("review")
        memo = job.input("memo")
        if crash == "before":
            os._exit(41)
        await job.dispatch(memo)
        if crash == "after":
            os._exit(42)

    async def publish(job: Job) -> None:
        calls.append("publish")
        await job.dispatch(job.input("notice"))

    return Runtime(
        sources={
            "start": Document("begin", "1", PUBLIC),
            "memo": Document("synthetic application", "1", STAFF),
            "timer": Document("tick", "1", PUBLIC),
            "notice": Document("Final at 18:00", "1", PUBLIC),
        },
        routes={"desk": Route(STAFF), "news": Route(PUBLIC)},
        handlers={"review": review, "publish": publish},
    )


class WorkflowCrashTests(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(self.enterContext(TemporaryDirectory())) / "workflow.db"

    def interrupt(self, when: str) -> SQLiteWorkflow:
        script = Path(__file__).resolve()
        child = subprocess.run(
            [sys.executable, "-B", str(script), "--crash-worker", str(self.path), when],
            env={**os.environ, "PYTHONPATH": str(script.parents[1] / "src")},
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(child.returncode, {"before": 41, "after": 42}[when], child.stderr)
        return SQLiteWorkflow(self.path, domain="tenant")

    def check_recovery(self, when: str, expected: JobState) -> None:
        store = self.interrupt(when)
        initial = store.inspect(KEY)
        first, sibling = initial.jobs
        self.assertEqual((first.name, sibling.name), ("review", "publish"))
        self.assertEqual((first.state, sibling.state), (expected, JobState.PENDING))
        self.assertEqual(first.receipt is not None, when == "after")
        self.assertIsNone(sibling.receipt)
        self.assertFalse(initial.report.ok)

        calls: list[str] = []
        result = asyncio.run(store.resume(_runtime(calls), PLAN, key=KEY, revision="v1"))
        self.assertEqual(calls, ["publish"])
        self.assertEqual(result.jobs[0], first)
        self.assertEqual(result.jobs[1].state, JobState.DELIVERED)
        self.assertIsNotNone(result.jobs[1].receipt)
        self.assertEqual(result.receipts, initial.receipts + (result.jobs[1].receipt,))
        self.assertEqual(result.report.ok, when == "after")
        # A committed effect cannot certify that its handler finished.
        self.assertFalse(result.ok)

        reopened = SQLiteWorkflow(self.path, domain="tenant")
        again = asyncio.run(reopened.resume(_runtime(calls), PLAN, key=KEY, revision="v1"))
        self.assertEqual(calls, ["publish"])
        self.assertEqual(again.jobs, result.jobs)
        self.assertEqual(again.receipts, result.receipts)

    def test_death_before_dispatch_preserves_unresolved_claim(self) -> None:
        self.check_recovery("before", JobState.STARTED)

    def test_death_after_dispatch_preserves_original_receipt(self) -> None:
        self.check_recovery("after", JobState.COMMITTED)

    def test_pending_sibling_checks_live_rights_and_denial_is_terminal(self) -> None:
        store = self.interrupt("after")
        committed = store.inspect(KEY).receipts
        calls: list[str] = []
        runtime = _runtime(calls)
        runtime.set_rights("notice", "1", STAFF)
        denied = asyncio.run(store.resume(runtime, PLAN, key=KEY, revision="v1"))
        self.assertEqual(denied.jobs[1].state, JobState.DENIED)
        self.assertEqual(denied.receipts, committed)
        self.assertFalse(denied.report.ok)
        runtime.set_rights("notice", "1", PUBLIC)
        again = asyncio.run(store.resume(runtime, PLAN, key=KEY, revision="v1"))
        self.assertEqual(calls, ["publish"])
        self.assertEqual(again.jobs, denied.jobs)
        self.assertEqual(again.receipts, committed)


if __name__ == "__main__" and sys.argv[1:2] == ["--crash-worker"]:
    workflow = SQLiteWorkflow(Path(sys.argv[2]), domain="tenant")
    asyncio.run(workflow.start(_runtime([], sys.argv[3]), PLAN, key=KEY, revision="v1"))
