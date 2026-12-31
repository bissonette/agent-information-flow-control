"""A restart must identify the original work before it can invoke a handler."""

import asyncio
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_ifc import Document, Job, JobSpec, MemoryReceiver, Plan, Readers, Route, Runtime, Value
from agent_ifc.adapters import AdapterError, JobState, SQLiteReceiver, SQLiteWorkflow

STAFF = Readers.of("staff")
DESK = Route(STAFF)
DOC = Document("private synthetic memo", "v2", STAFF)
SPEC = JobSpec("review", "start", ("memo",), "send", "desk", "office", max_inferences=0)
PLAN = Plan((SPEC,))
KEY = "request-14"


def _worker(job: Job, args: tuple[Value, ...]) -> Value:
    return job.input("memo")


class WorkflowBindingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.path = Path(self.enterContext(TemporaryDirectory())) / "workflow.db"
        self.store = SQLiteWorkflow(self.path, domain="tenant")
        self.calls = 0

    def app(
        self, *, doc=DOC, route=DESK, profile=("memo",), policy="p1",
        receiver=None, handler=None,
    ) -> Runtime:
        async def send(job: Job) -> None:
            self.calls += 1
            await job.dispatch(job.input("memo"))

        return Runtime(
            {"start": Document("begin", "v1", Readers.all()), "memo": doc},
            {"desk": route, "archive": DESK},
            {"send": handler or send},
            delegates={"reader": _worker},
            delegate_inputs={"reader": profile},
            policy_version=policy,
            receiver=receiver,
        )

    async def test_missing_resume_and_duplicate_start_do_not_run_handlers(self) -> None:
        with self.assertRaises(AdapterError):
            await self.store.resume(self.app(), PLAN, key=KEY, revision="v1")
        self.assertEqual(self.calls, 0)
        first = await self.store.start(self.app(), PLAN, key=KEY, revision="v1")
        self.assertTrue(first.ok)
        self.assertNotIn(DOC.text, repr(first))
        with self.assertRaises(AdapterError) as error:
            await self.store.start(self.app(), PLAN, key=KEY, revision="v1")
        self.assertNotIn(DOC.text, str(error.exception))
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.store.inspect(KEY).receipts, first.receipts)

    async def test_resume_rejects_changed_bindings_even_for_completed_work(self) -> None:
        first = await self.store.start(self.app(), PLAN, key=KEY, revision="v1")
        for field, app, spec, revision in (
            ("plan", self.app(), replace(SPEC, required=0), "v1"),
            ("revision", self.app(), SPEC, "v2"),
            ("policy", self.app(policy="p2"), SPEC, "v1"),
            ("route", self.app(), replace(SPEC, route="archive"), "v1"),
            ("audience", self.app(route=Route(Readers.all())), SPEC, "v1"),
            ("worker grant", self.app(profile=()), SPEC, "v1"),
            ("body", self.app(doc=replace(DOC, text="changed private memo")), SPEC, "v1"),
            ("version", self.app(doc=replace(DOC, version="v3")), SPEC, "v1"),
            ("ceiling", self.app(doc=replace(DOC, readers=Readers.all())), SPEC, "v1"),
        ):
            with self.subTest(field=field):
                with self.assertRaises(AdapterError) as error:
                    await self.store.resume(app, Plan((spec,)), key=KEY, revision=revision)
                self.assertNotIn(DOC.text, str(error.exception))
                self.assertNotIn("changed private memo", str(error.exception))
        with self.assertRaises(AdapterError):
            other = SQLiteWorkflow(self.path, domain="different")
            await other.resume(self.app(), PLAN, key=KEY, revision="v1")
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.store.inspect(KEY).receipts, first.receipts)

    async def test_external_effects_rejected_before_claim(self) -> None:
        for limit in (None, 1):
            plan = Plan((replace(SPEC, max_inferences=limit),))
            with self.assertRaises(ValueError):
                await self.store.start(self.app(), plan, key=KEY, revision="v1")
        with self.assertRaises(ValueError):
            app = self.app(receiver=MemoryReceiver())
            await self.store.start(app, PLAN, key=KEY, revision="v1")
        self.assertEqual(self.calls, 0)
        self.assertTrue((await self.store.start(self.app(), PLAN, key=KEY, revision="v1")).ok)

    async def test_overlapping_resumes_cannot_steal_an_active_job(self) -> None:
        entered, release = asyncio.Event(), asyncio.Event()

        async def pause(job: Job) -> None:
            self.calls += 1
            entered.set()
            await release.wait()
            await job.dispatch(job.input("memo"))

        async def resume():
            other = SQLiteWorkflow(self.path, domain="tenant")
            return await other.resume(self.app(handler=pause), PLAN, key=KEY, revision="v1")

        active = asyncio.create_task(
            self.store.start(self.app(handler=pause), PLAN, key=KEY, revision="v1")
        )
        try:
            async with asyncio.timeout(10):
                await entered.wait()
                for report in await asyncio.gather(resume(), resume()):
                    self.assertEqual(report.jobs[0].state, JobState.STARTED)
                    self.assertFalse(report.ok)
                    self.assertEqual(report.receipts, ())
        finally:
            release.set()
            final = await active
        self.assertEqual(self.calls, 1)
        self.assertTrue(final.ok)
        self.assertEqual(len(final.receipts), 1)
        self.assertEqual(self.store.inspect(KEY).receipts, final.receipts)

    async def test_revocation_after_read_blocks_commit(self) -> None:
        async def revoke(job: Job) -> None:
            value = job.input("memo")
            runtime.set_rights("memo", DOC.version, Readers.of("other"))
            await job.dispatch(value)

        runtime = self.app(handler=revoke)
        result = await self.store.start(runtime, PLAN, key=KEY, revision="v1")
        self.assertEqual(result.jobs[0].state, JobState.DENIED)
        self.assertFalse(result.report.ok)
        self.assertEqual(result.receipts, ())
        self.assertNotIn(DOC.text, repr(result))

    def test_mailbox_and_workflow_formats_are_distinct(self) -> None:
        mailbox = self.path.with_name("mailbox.db")
        SQLiteReceiver(mailbox)
        before = mailbox.read_bytes()
        with self.assertRaises(AdapterError):
            SQLiteWorkflow(mailbox, domain="tenant")
        self.assertEqual(mailbox.read_bytes(), before)
        with self.assertRaises(AdapterError):
            SQLiteReceiver(self.path)
