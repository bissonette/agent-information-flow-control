"""Verify that claims, receipts and terminal outcomes survive repeated resumes."""

import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_ifc import (
    Delegate,
    Document,
    Handler,
    Job,
    JobSpec,
    Plan,
    Readers,
    Route,
    Runtime,
    Value,
)
from agent_ifc.adapters import JobState, SQLiteWorkflow

NOTICE = "Synthetic bulletin at noon"
MEMO = "Private synthetic application"
ERROR = "Sensitive handler details"


class WorkflowStateTests(unittest.IsolatedAsyncioTestCase):
    async def check_state(
        self, handler: Handler, state: JobState, *, required: int = 0, delivered: bool = False,
        ok: bool = False, worker: Delegate | None = None, cancel_at: asyncio.Event | None = None,
    ) -> None:
        calls = 0

        async def counted(job: Job) -> None:
            nonlocal calls
            calls += 1
            await handler(job)

        path = Path(self.enterContext(TemporaryDirectory())) / "workflow.db"
        store = SQLiteWorkflow(path, domain="tenant")
        runtime = Runtime(
            {"notice": Document(NOTICE, "1", Readers.all()),
             "memo": Document(MEMO, "1", Readers.of("staff"))},
            {"news": Route(Readers.all())},
            {"send": counted},
            delegates={"reader": worker} if worker else None,
            delegate_inputs={"reader": ("memo",)} if worker else None,
        )
        plan = Plan((JobSpec("op", "notice", ("memo",), "send", "news", "x",
                             required=required, max_inferences=0),))
        start = store.start(runtime, plan, key="key", revision="v1")
        if cancel_at is None:
            result = await start
        else:
            task = asyncio.create_task(start)
            try:
                await asyncio.wait_for(cancel_at.wait(), timeout=5)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            result = store.inspect("key")

        self.assertEqual(result.jobs[0].state, state)
        self.assertEqual(len(result.receipts), int(delivered))
        self.assertEqual(result.report.ok, required == int(delivered))
        self.assertEqual(result.ok, ok)
        for secret in (NOTICE, MEMO, ERROR):
            self.assertNotIn(secret, repr(result))
        for _ in range(2):
            reopened = SQLiteWorkflow(path, domain="tenant")
            again = await reopened.resume(runtime, plan, key="key", revision="v1")
            self.assertEqual(again, result)
        self.assertEqual(calls, 1)

    async def test_cancellation_never_reclaims_a_started_or_committed_job(self) -> None:
        for sent, state in ((False, JobState.STARTED), (True, JobState.COMMITTED)):
            with self.subTest(sent=sent):
                paused = asyncio.Event()

                async def pause(job: Job, sent=sent, paused=paused) -> None:
                    if sent:
                        await job.dispatch(job.input("notice"))
                    paused.set()
                    await asyncio.Event().wait()

                await self.check_state(pause, state, required=1, delivered=sent, cancel_at=paused)

    async def test_failure_after_commit_retains_the_original_receipt(self) -> None:
        for sent in (False, True):
            with self.subTest(sent=sent):
                async def fail(job: Job, sent=sent) -> None:
                    if sent:
                        await job.dispatch(job.input("notice"))
                    raise RuntimeError(ERROR)

                await self.check_state(fail, JobState.FAILED, required=1, delivered=sent)

    async def test_no_delivery_can_be_an_expected_skip_or_unresolved_evidence(self) -> None:
        async def skip(job: Job) -> None:
            return

        async def unknown(job: Job) -> None:
            notice = job.input("notice")
            job.unknown()
            await job.dispatch(notice)

        await self.check_state(skip, JobState.SKIPPED, ok=True)
        await self.check_state(unknown, JobState.UNKNOWN)

    async def test_only_the_worker_reads_the_private_input(self) -> None:
        class ReviewError(Exception):
            pass

        async def parent(job: Job) -> None:
            notice = job.input("notice")
            try:
                job.delegate("reader", grant_inputs=("memo",))
            except ReviewError:
                pass
            await job.dispatch(notice)

        for failed in (False, True):
            with self.subTest(failed=failed):
                def read(job: Job, args: tuple[Value, ...], failed=failed) -> Value:
                    status = job.generate(lambda _: "done")
                    job.input("memo")
                    if failed:
                        raise ReviewError(ERROR)
                    return status

                await self.check_state(parent, JobState.DENIED, worker=read, ok=True)
