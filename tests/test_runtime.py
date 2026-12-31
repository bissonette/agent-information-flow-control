"""Runtime checks using only synthetic data and trusted local adapters."""

import asyncio
import unittest
from dataclasses import replace
from unittest.mock import Mock

from agent_ifc import (
    Document,
    FlowBlocked,
    Handler,
    Job,
    JobSpec,
    Kind,
    Plan,
    Readers,
    Route,
    Runtime,
    Value,
    Verdict,
)

ALL = Readers.all()
STAFF = Readers.of("a", "b")
A = Readers.of("a")
SOURCES = {
    "start": Document("begin", "v1", ALL),
    "template": Document("final", "v3", ALL),
    "private": Document("never-log-this", "v7", STAFF),
}
JOB = JobSpec("publish", "start", ("template", "private"), "h", "out", "a")
PLAN = Plan((JOB,))


def app(handler: Handler, audience: Readers = ALL) -> Runtime:
    return Runtime(SOURCES, {"out": Route(audience)}, {"h": handler})


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_unregistered_input_forged_and_expired_references(self) -> None:
        previous: list[tuple[Job, Value]] = []

        async def handler(job: Job) -> None:
            current = job.input("template")
            with self.assertRaises(PermissionError):
                job.input("private")
            with self.assertRaises(ValueError):
                job.inspect(Value(current.node_id))
            if previous:
                with self.assertRaises(ValueError):
                    job.inspect(previous[0][1])
            previous.append((job, current))
            await job.dispatch(current)
            with self.assertRaises(PermissionError):
                await job.dispatch(current)

        runtime = app(handler)
        plan = Plan((replace(JOB, inputs=("template",)),))
        one = await runtime.run(plan)
        two = await runtime.run(plan)
        self.assertTrue(one.ok and two.ok)
        self.assertNotEqual(one.run_id, two.run_id)
        with self.assertRaises(RuntimeError):
            previous[0][0].inspect(previous[0][1])

    async def test_trigger_and_document_retain_rights_as_of_actual_read(self) -> None:
        async def run_case(name: str) -> None:
            doc = SOURCES[name]

            async def handler(job: Job) -> None:
                job.input("private")
                runtime.set_rights(name, doc.version, ALL)
                await job.dispatch(job.input("template"))

            runtime = app(handler, STAFF)
            runtime.set_rights(name, doc.version, A)
            result = await runtime.run(PLAN)
            self.assertEqual(result.decisions[0].verdict, Verdict.DENY)
            self.assertFalse(result.deliveries)

        for name in ("private", "start"):
            with self.subTest(source=name):
                await run_case(name)

    async def test_unknown_at_read_is_not_cured_by_later_rights(self) -> None:
        async def handler(job: Job) -> None:
            data = job.input("private")
            runtime.set_rights("private", "v7", STAFF)
            await job.dispatch(data)

        runtime = app(handler, STAFF)
        runtime.set_rights("private", "v7", None)
        result = await runtime.run(PLAN)
        self.assertEqual(result.decisions[0].verdict, Verdict.UNKNOWN)
        self.assertFalse(result.deliveries)

    async def test_error_return_carries_missing_evidence(self) -> None:
        def worker(child: Job, args: tuple[Value, ...]) -> Value:
            child.unknown()
            raise LookupError("never-log-this")

        async def handler(job: Job) -> None:
            notice = job.input("template")
            with self.assertRaises(LookupError):
                job.delegate("worker")
            await job.dispatch(notice)

        runtime = Runtime(SOURCES, {"out": Route(ALL)}, {"h": handler}, delegates={"worker": worker})
        result = await runtime.run(PLAN)
        self.assertEqual(result.decisions[0].verdict, Verdict.UNKNOWN)
        self.assertFalse(result.deliveries)
        self.assertNotIn("never-log-this", repr(result))
        action = result.graph.get(result.events[-1].node_id)
        context = next(e.parent for e in action.parents if e.kind == Kind.CONTROL)
        self.assertEqual(context.operation, "worker_failed")

    async def test_missing_live_rights_cannot_erase_a_known_ceiling(self) -> None:
        async def handler(job: Job) -> None:
            await job.dispatch(job.input("private"))

        runtime = app(handler, ALL)
        runtime.set_rights("private", "v7", None)
        result = await runtime.run(PLAN)
        self.assertEqual(result.decisions[0].verdict, Verdict.DENY)
        self.assertIn("INCOMPLETE_PROVENANCE", result.decisions[0].reasons)
        self.assertFalse(result.deliveries)

    async def test_program_counter_on_two_nested_delegations(self) -> None:
        def leaf(job: Job, args: tuple[Value, ...]) -> Value:
            with self.assertRaises(PermissionError):
                job.input("private")
            return job.generate(lambda _: "constant")

        def worker(job: Job, args: tuple[Value, ...]) -> Value:
            return job.delegate("leaf")

        async def handler(job: Job) -> None:
            job.input("private")
            await job.dispatch(job.delegate("worker"))

        runtime = Runtime(SOURCES, {"out": Route(ALL)}, {"h": handler},
                          delegates={"worker": worker, "leaf": leaf})
        result = await runtime.run(PLAN)
        self.assertEqual(result.decisions[0].verdict, Verdict.DENY)
        node = result.graph.get(result.events[-1].node_id)
        root = next(r for r in node.evidence.roots if r.source_id == "private")
        self.assertTrue(result.graph.path(node, root))
        self.assertNotIn("never-log-this", repr(result))

    async def test_provider_is_checked_before_invocation(self) -> None:
        provider = Mock(return_value="summary")

        async def handler(job: Job) -> None:
            data = job.input("private")
            with self.assertRaises(FlowBlocked):
                job.infer("cloud", provider, data)
            with self.assertRaises(FlowBlocked):
                job.infer("out", provider, data)
            with self.assertRaises(PermissionError):
                job.infer("unregistered", provider, data)
            provider.assert_not_called()
            value = job.infer("local", provider, data)
            await job.dispatch(value)

        routes = {"out": Route(ALL), "cloud": Route(ALL, inference=True),
                  "local": Route(A, inference=True)}
        result = await Runtime(SOURCES, routes, {"h": handler}).run(PLAN)
        self.assertFalse(result.failures)
        provider.assert_called_once_with(("never-log-this",))
        self.assertEqual(result.decisions[0].verdict, Verdict.DENY)
        self.assertNotIn("never-log-this", repr(result))

    async def test_timeout_does_not_cancel_an_independent_root(self) -> None:
        async def blocked(job: Job) -> None:
            await asyncio.Event().wait()

        async def release(job: Job) -> None:
            await asyncio.sleep(0)
            await job.dispatch(job.input("template"))

        other = replace(JOB, handler="hang", name="slow", isolation="b", timeout=0.01)
        runtime = Runtime(SOURCES, {"out": Route(ALL)}, {"h": release, "hang": blocked})
        result = await runtime.run(Plan((other, JOB)))
        self.assertEqual(result.failures, ("slow",))
        self.assertEqual([d.operation_id for d in result.deliveries], ["publish"])
        self.assertFalse(result.report.ok)
        self.assertFalse(result.ok)

    async def test_plan_rejected_before_first_effect(self) -> None:
        called = False

        async def handler(job: Job) -> None:
            nonlocal called
            called = True

        other = replace(JOB, handler="missing", name="another", isolation="b")
        with self.assertRaises(ValueError):
            await app(handler).run(Plan((JOB, other)))
        self.assertFalse(called)
