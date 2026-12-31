"""Reopen a workflow after SQLite has written uncommitted pages to disk."""

import asyncio
import os
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_ifc import Document, Job, JobSpec, Plan, Readers, Route, Runtime
from agent_ifc.adapters import JobState, SQLiteWorkflow


def _interrupt_write(path: Path) -> None:
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("PRAGMA journal_mode=DELETE")
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA cache_size=3")
    db.execute("PRAGMA cache_spill=ON")
    db.execute("BEGIN IMMEDIATE")
    db.execute("UPDATE jobs SET state='PENDING'")
    # Outgrow the page cache so SQLite has to spill before COMMIT.
    db.execute("UPDATE deliveries SET body=?", ("x" * (2 * 1024 * 1024),))
    os._exit(47)


class WorkflowRollbackTests(unittest.TestCase):
    def test_hot_journal_is_rolled_back_before_reading_job_state(self) -> None:
        path = Path(self.enterContext(TemporaryDirectory())) / "workflow.db"
        calls = []

        async def send(job: Job) -> None:
            calls.append("send")
            await job.dispatch(job.input("notice"))

        runtime = Runtime(
            {"notice": Document("Ready", "1", Readers.all())},
            {"news": Route(Readers.all())},
            {"send": send},
        )
        plan = Plan((JobSpec("op", "notice", (), "send", "news", "x", max_inferences=0),))
        store = SQLiteWorkflow(path, domain="tenant")
        original = asyncio.run(store.start(runtime, plan, key="key", revision="v1"))
        self.assertEqual(original.jobs[0].state, JobState.DELIVERED)
        size = path.stat().st_size
        script = Path(__file__).resolve()
        child = subprocess.run(
            [sys.executable, "-B", str(script), "--spill", str(path)],
            env={**os.environ, "PYTHONPATH": str(script.parents[1] / "src")},
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(child.returncode, 47, child.stderr)
        self.assertGreater(path.stat().st_size, size)
        self.assertGreater(Path(str(path) + "-journal").stat().st_size, 512)

        reopened = SQLiteWorkflow(path, domain="tenant")
        self.assertEqual(reopened.inspect("key"), original)
        self.assertEqual(path.stat().st_size, size)
        recovered = asyncio.run(reopened.resume(runtime, plan, key="key", revision="v1"))
        self.assertEqual(recovered, original)
        self.assertEqual(calls, ["send"])


if __name__ == "__main__" and sys.argv[1:2] == ["--spill"]:
    _interrupt_write(Path(sys.argv[2]))
