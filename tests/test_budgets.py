"""Check attempt limits, failure propagation and independent root jobs."""

from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace
from typing import cast
from unittest.mock import Mock

from agent_ifc import (
    BudgetExceeded,
    Document,
    FlowBlocked,
    Job,
    JobSpec,
    Kind,
    Plan,
    Readers,
    Route,
    Runtime,
    Value,
)

PUBLIC = Readers.all()
SOURCES = {
    "start": Document("notice", "v1", PUBLIC),
    "private": Document("private", "v1", Readers.of("reviewer")),
}
ROUTES = {"out": Route(PUBLIC), "model": Route(PUBLIC, inference=True)}
SPEC = JobSpec("release", "start", ("private",), "main", "out", "a")
TOML = """
version = 1
[[jobs]]
name = "release"
trigger = "start"
inputs = ["private"]
handler = "main"
route = "out"
isolation = "a"
"""


class BudgetPlanTests(unittest.TestCase):
    def test_limits_are_optional_in_v1_and_follow_timeout(self) -> None:
        self.assertEqual(Plan.from_toml(TOML), Plan((SPEC,)))
        self.assertIsNone(SPEC.max_delegations)
        self.assertIsNone(SPEC.max_inferences)
        parsed = Plan.from_toml(TOML + "timeout = 5\nmax_delegations = 2\nmax_inferences = 0")
        expected = JobSpec("release", "start", ("private",), "main", "out", "a", 1, 5, 2, 0)
        self.assertEqual(parsed.jobs, (expected,))

    def test_limits_are_nonnegative_integers(self) -> None:
        for field in ("max_delegations", "max_inferences"):
            for value in ("true", "false", "1.0", "'1'", "-1", "[]"):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    Plan.from_toml(TOML + f"{field} = {value}")
        for value in (True, False, 1.0, "1"):
            with self.assertRaises(TypeError):
                replace(SPEC, max_delegations=cast(int, value))
            with self.assertRaises(TypeError):
                replace(SPEC, max_inferences=cast(int, value))
        with self.assertRaises(ValueError):
            replace(SPEC, max_delegations=-1)
        with self.assertRaises(ValueError):
            replace(SPEC, max_inferences=-1)


class BudgetRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_zero_blocks_before_callbacks_and_preserves_private_context(self) -> None:
        callback = Mock()
        caught: list[BudgetExceeded] = []

        async def handler(job: Job) -> None:
            notice = job.input("start")
            job.inspect(job.input("private"))
            with self.assertRaises(BudgetExceeded) as delegate:
                job.delegate("editor", notice)
            with self.assertRaises(BudgetExceeded) as infer:
                job.infer("model", callback, notice)
            caught.extend((delegate.exception, infer.exception))
            await job.dispatch(notice)

        runtime = Runtime(SOURCES, ROUTES, {"main": handler}, delegates={"editor": callback})
        spec = replace(SPEC, max_delegations=0, max_inferences=0, required=0)
        result = await runtime.run(Plan((spec,)))
        self.assertTrue(result.ok)
        callback.assert_not_called()
        self.assertEqual(result.deliveries, ())
        self.assertEqual([d.verdict for d in result.decisions], ["DENY"])
        self.assertEqual([e.resource for e in caught], ["delegations", "inferences"])
        dispatch = result.graph.get(result.events[-1].node_id)
        context = next(e.parent for e in dispatch.parents if e.kind == Kind.CONTROL)
        self.assertEqual(context.id, caught[-1].node_id)
        for error in caught:
            self.assertEqual(error.limit, 0)
            node = result.graph.get(error.node_id)
            self.assertEqual(node.operation, f"budget_exhausted.{error.resource}")
            self.assertIn("private", {root.source_id for root in node.evidence.roots})

    async def test_three_levels_share_the_same_counter(self) -> None:
        visits: list[int] = []

        def worker(job: Job, args: tuple[Value, ...]) -> Value:
            visits.append(len(visits) + 1)
            if len(visits) == 3:
                return args[0]
            return job.delegate("next", *args)

        async def handler(job: Job) -> None:
            await job.dispatch(job.delegate("next", job.input("start")))

        runtime = Runtime(SOURCES, ROUTES, {"main": handler}, delegates={"next": worker})
        for limit in (None, 3, 2):
            with self.subTest(limit=limit):
                visits.clear()
                result = await runtime.run(Plan((replace(SPEC, max_delegations=limit),)))
                if limit == 2:
                    self.assertEqual(visits, [1, 2])
                    self.assertEqual(result.failures, ("release",))
                    self.assertFalse(result.deliveries)
                else:
                    self.assertTrue(result.ok)
                    self.assertEqual(visits, [1, 2, 3])
                    self.assertEqual(result.deliveries[0].text, "notice")

    async def test_worker_failure_spends_attempt_and_retains_unknown_evidence(self) -> None:
        worker = Mock()

        def broken(job: Job, args: tuple[Value, ...]) -> Value:
            job.unknown()
            raise LookupError("injected failure")

        async def handler(job: Job) -> None:
            notice = job.input("start")
            with self.assertRaises(LookupError):
                job.delegate("broken")
            for _ in range(2):
                with self.assertRaises(BudgetExceeded):
                    job.delegate("retry")
            await job.dispatch(notice)

        runtime = Runtime(
            SOURCES, ROUTES, {"main": handler}, delegates={"broken": broken, "retry": worker}
        )
        result = await runtime.run(Plan((replace(SPEC, max_delegations=1, required=0),)))
        self.assertTrue(result.ok)
        worker.assert_not_called()
        self.assertEqual([d.verdict for d in result.decisions], ["UNKNOWN"])

    async def test_denial_and_model_exception_both_count(self) -> None:
        model = Mock(side_effect=TimeoutError)

        async def handler(job: Job) -> None:
            with self.assertRaises(TimeoutError):
                job.infer("model", model, job.input("start"))
            secret = job.input("private")
            with self.assertRaises(FlowBlocked):
                job.infer("model", model, secret)
            with self.assertRaises(BudgetExceeded):
                job.infer("model", model, secret)

        runtime = Runtime(SOURCES, ROUTES, {"main": handler})
        result = await runtime.run(Plan((replace(SPEC, max_inferences=2, required=0),)))
        self.assertTrue(result.ok)
        model.assert_called_once_with(("notice",))
        self.assertEqual([e.status for e in result.events], ["INFERENCE", "BLOCKED_INFERENCE"])

    async def test_child_cannot_call_model_or_reset_parent_allowance(self) -> None:
        model = Mock()

        def worker(job: Job, args: tuple[Value, ...]) -> Value:
            with self.assertRaises(PermissionError):
                job.infer("model", model, *args)
            with self.assertRaises(PermissionError):
                job.delegate("unregistered")
            return args[0]

        async def handler(job: Job) -> None:
            notice = job.delegate("worker", job.input("start"))
            with self.assertRaises(BudgetExceeded):
                job.infer("model", model, notice)
            with self.assertRaises(BudgetExceeded):
                job.delegate("worker", notice)
            await job.dispatch(notice)

        runtime = Runtime(SOURCES, ROUTES, {"main": handler}, delegates={"worker": worker})
        result = await runtime.run(Plan((replace(SPEC, max_delegations=2, max_inferences=1),)))
        self.assertTrue(result.ok)
        self.assertEqual(result.deliveries[0].text, "notice")
        model.assert_not_called()

    async def test_budget_is_local_to_each_root_and_each_run(self) -> None:
        model = Mock(return_value="scheduled")

        def worker(job: Job, args: tuple[Value, ...]) -> Value:
            return args[0]

        async def spend(job: Job) -> None:
            value = job.delegate("worker", job.input("start"))
            job.infer("model", model, value)
            job.infer("model", model, value)

        async def release(job: Job) -> None:
            await asyncio.sleep(0)
            value = job.delegate("worker", job.input("start"))
            await job.dispatch(job.infer("model", model, value))

        runtime = Runtime(
            SOURCES, ROUTES, {"main": release, "spend": spend}, delegates={"worker": worker}
        )
        release_spec = replace(SPEC, max_delegations=1, max_inferences=1)
        sibling = replace(release_spec, name="review", handler="spend", isolation="b", required=0)
        for _ in range(2):
            result = await runtime.run(Plan((sibling, release_spec)))
            self.assertEqual(result.failures, ("review",))
            self.assertTrue(result.report.ok)
            self.assertEqual([d.operation_id for d in result.deliveries], ["release"])
        self.assertEqual(model.call_count, 4)
