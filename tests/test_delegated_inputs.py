"""Read grants must narrow at each delegation and preserve actual dependencies."""

from __future__ import annotations

import unittest
from contextlib import closing
from dataclasses import replace
from typing import cast
from unittest.mock import Mock

from agent_ifc import (
    Delegate,
    Document,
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
STAFF = Readers.of("reviewer", "judge")
REVIEWER = Readers.of("reviewer")
PRIVATE = ("private",)
SOURCES = {
    "start": Document("begin", "v1", ALL),
    "template": Document("18:00", "v1", ALL),
    "private": Document("hidden-note", "v2", STAFF),
    "restricted": Document("review", "v3", REVIEWER),
}
ROUTES = {"news": Route(ALL), "staff": Route(STAFF), "model": Route(STAFF, inference=True)}
SPEC = JobSpec("publish", "start", ("template", "private"), "main", "news", "release")


def app(handler: Handler, worker: Delegate) -> Runtime:
    return Runtime(
        SOURCES,
        ROUTES,
        {"main": handler},
        delegates={"worker": worker},
        delegate_inputs={"worker": PRIVATE},
    )


class DelegatedInputTests(unittest.IsolatedAsyncioTestCase):
    def test_invalid_profiles_are_rejected_during_registration(self) -> None:
        worker = Mock()
        for profile in (
            {"absent": PRIVATE},
            {"worker": ("absent",)},
            {"worker": ("private", "private")},
        ):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                Runtime(SOURCES, ROUTES, {}, delegates={"worker": worker}, delegate_inputs=profile)
        for malformed in ("private", ["private"]):
            with self.assertRaises(TypeError):
                Runtime(
                    SOURCES,
                    ROUTES,
                    {},
                    delegates={"worker": worker},
                    delegate_inputs={"worker": cast(tuple[str, ...], malformed)},
                )
        worker.assert_not_called()

    async def test_no_profile_no_explicit_read_authority(self) -> None:
        worker = Mock()

        async def handler(job: Job) -> None:
            with self.assertRaises(PermissionError):
                job.delegate("worker", grant_inputs=PRIVATE)
            await job.dispatch(job.input("template"))

        runtime = Runtime(SOURCES, ROUTES, {"main": handler}, delegates={"worker": worker})
        result = await runtime.run(Plan((SPEC,)))
        self.assertTrue(result.ok)
        worker.assert_not_called()

    async def test_validate_entire_request_before_invoking_worker(self) -> None:
        worker = Mock()

        async def handler(job: Job) -> None:
            # A trigger is readable locally but cannot be granted unless declared as input.
            self.assertEqual(job.inspect(job.input("start")), "begin")
            for names in (("start",), ("restricted",), ("template", "private")):
                with self.assertRaises(PermissionError):
                    job.delegate("worker", grant_inputs=names)
            with self.assertRaises(ValueError):
                job.delegate("worker", grant_inputs=("private", "private"))
            with self.assertRaises(TypeError):
                job.delegate("worker", grant_inputs=cast(tuple[str, ...], ["private"]))
            await job.dispatch(job.input("template"))

        runtime = Runtime(
            SOURCES,
            ROUTES,
            {"main": handler},
            delegates={"worker": worker},
            delegate_inputs={"worker": ("start", "private", "restricted")},
        )
        result = await runtime.run(Plan((SPEC,)))
        self.assertTrue(result.ok)
        worker.assert_not_called()

    async def test_grant_is_per_call_and_expired_worker_cannot_read(self) -> None:
        children: list[Job] = []

        def worker(child: Job, args: tuple[Value, ...]) -> Value:
            children.append(child)
            if len(children) == 1:
                return child.input("private")
            with self.assertRaises(PermissionError):
                child.input("private")
            return args[0]

        async def handler(job: Job) -> None:
            secret = job.delegate("worker", grant_inputs=PRIVATE)
            # Receiving a labeled argument alone does not grant source access.
            await job.dispatch(job.delegate("worker", secret))

        result = await app(handler, worker).run(Plan((replace(SPEC, route="staff"),)))
        self.assertTrue(result.ok)
        self.assertEqual(result.deliveries[0].text, "hidden-note")
        self.assertEqual(len(children), 2)
        with self.assertRaises(RuntimeError):
            children[0].input("private")

    async def test_unused_grant_does_not_add_a_source_dependency(self) -> None:
        def worker(child: Job, args: tuple[Value, ...]) -> Value:
            return args[0]

        async def handler(job: Job) -> None:
            notice = job.delegate("worker", job.input("template"), grant_inputs=PRIVATE)
            await job.dispatch(notice)

        result = await app(handler, worker).run(Plan((SPEC,)))
        self.assertTrue(result.ok)
        self.assertEqual(result.deliveries[0].text, "18:00")
        effect = result.graph.get(result.events[-1].node_id)
        self.assertNotIn("private", {ref.source_id for ref in effect.evidence.roots})

    async def test_registered_profile_is_a_snapshot(self) -> None:
        profiles = {"worker": ("start",)}

        def worker(child: Job, args: tuple[Value, ...]) -> Value:
            return child.input("start")

        async def handler(job: Job) -> None:
            with self.assertRaises(PermissionError):
                job.delegate("worker", grant_inputs=PRIVATE)
            await job.dispatch(job.delegate("worker", grant_inputs=("start",)))

        runtime = Runtime(
            SOURCES, ROUTES, {"main": handler}, delegates={"worker": worker},
            delegate_inputs=profiles,
        )
        profiles["worker"] = PRIVATE
        # A trigger can be delegated when it is also a declared input.
        spec = replace(SPEC, inputs=("start", "private"))
        result = await runtime.run(Plan((spec,)))
        self.assertTrue(result.ok)
        self.assertEqual(result.deliveries[0].text, "begin")

    async def test_intermediate_worker_cannot_restore_an_omitted_grant(self) -> None:
        leaf = Mock()

        def middle(child: Job, args: tuple[Value, ...]) -> Value:
            with self.assertRaises(PermissionError):
                child.input("private")
            with self.assertRaises(PermissionError):
                child.delegate("leaf", grant_inputs=PRIVATE)
            return child.input("template")

        def first(child: Job, args: tuple[Value, ...]) -> Value:
            return child.delegate("middle", grant_inputs=("template",))

        async def handler(job: Job) -> None:
            await job.dispatch(job.delegate("first", grant_inputs=SPEC.inputs))

        runtime = Runtime(
            SOURCES,
            ROUTES,
            {"main": handler},
            delegates={"first": first, "middle": middle, "leaf": leaf},
            delegate_inputs={"first": SPEC.inputs, "middle": SPEC.inputs, "leaf": PRIVATE},
        )
        result = await runtime.run(Plan((SPEC,)))
        self.assertTrue(result.ok)
        leaf.assert_not_called()

    async def _check_leaf(self, *, raises: bool) -> None:
        reads: list[str] = []

        def leaf(child: Job, args: tuple[Value, ...]) -> Value:
            reads.append(child.inspect(child.input("private")))
            if raises:
                raise LookupError("private failure")
            return child.generate(lambda _: "constant")

        def middle(child: Job, args: tuple[Value, ...]) -> Value:
            return child.delegate("leaf", grant_inputs=PRIVATE)

        async def handler(job: Job) -> None:
            notice = job.input("template")
            if raises:
                with self.assertRaises(LookupError):
                    job.delegate("middle", grant_inputs=PRIVATE)
            else:
                job.delegate("middle", grant_inputs=PRIVATE)
            # Deliberately ignore the child's return and send an older public value.
            await job.dispatch(notice)

        runtime = Runtime(
            SOURCES,
            ROUTES,
            {"main": handler},
            delegates={"middle": middle, "leaf": leaf},
            delegate_inputs={"middle": PRIVATE, "leaf": PRIVATE},
        )
        result = await runtime.run(Plan((replace(SPEC, required=0),)))
        self.assertTrue(result.ok)
        self.assertEqual(reads, ["hidden-note"])
        self.assertEqual(result.decisions[0].verdict, Verdict.DENY)
        self.assertFalse(result.deliveries)
        action = result.graph.get(result.events[-1].node_id)
        context = next(e.parent for e in action.parents if e.kind == Kind.CONTROL)
        source = next(ref for ref in context.evidence.roots if ref.source_id == "private")
        self.assertTrue(result.graph.path(context, source))

    async def test_only_leaf_reads_secret_and_returns_constant(self) -> None:
        await self._check_leaf(raises=False)

    async def test_only_leaf_reads_secret_and_raises(self) -> None:
        await self._check_leaf(raises=True)

    async def test_acl_snapshot_and_revalidation_for_worker_reads(self) -> None:
        def worker(child: Job, args: tuple[Value, ...]) -> Value:
            return child.input("private")

        async def check(before: Readers | None, after: Readers, verdict: Verdict) -> None:
            async def handler(job: Job) -> None:
                value = job.delegate("worker", grant_inputs=PRIVATE)
                runtime.set_rights("private", "v2", after)
                await job.dispatch(value)

            runtime = app(handler, worker)
            runtime.set_rights("private", "v2", before)
            result = await runtime.run(Plan((replace(SPEC, route="staff", required=0),)))
            self.assertTrue(result.ok)
            self.assertEqual(result.decisions[0].verdict, verdict)
            self.assertFalse(result.deliveries)

        await check(REVIEWER, STAFF, Verdict.DENY)
        await check(STAFF, REVIEWER, Verdict.DENY)
        await check(None, STAFF, Verdict.UNKNOWN)

    async def test_read_grant_cannot_invoke_provider_or_dispatch(self) -> None:
        provider = Mock(return_value="unused")

        def worker(child: Job, args: tuple[Value, ...]) -> Value:
            value = child.input("private")
            with self.assertRaises(PermissionError):
                child.infer("model", provider, value)
            # A delegate is synchronous. Advance the coroutine once while its job is active.
            with closing(child.dispatch(value)) as attempt, self.assertRaises(PermissionError):
                attempt.send(None)
            return value

        async def handler(job: Job) -> None:
            job.delegate("worker", grant_inputs=PRIVATE)

        result = await app(handler, worker).run(Plan((replace(SPEC, route="staff", required=0),)))
        self.assertTrue(result.ok)
        provider.assert_not_called()
        self.assertFalse(result.events)
        self.assertFalse(result.deliveries)
