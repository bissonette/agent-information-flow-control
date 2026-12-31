"""Verify operator-visible provenance against the runtime's actual edges."""

import json
from dataclasses import FrozenInstanceError, replace
from unittest import IsolatedAsyncioTestCase

from agent_ifc import (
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
from agent_ifc.explain import explain

PUBLIC = Readers.all()
PLAN = Plan((JobSpec("review", "start", ("memo", "guide"), "task", "news", "desk", 0),))


def _edit(child: Job, args: tuple[Value, ...]) -> Value:
    return child.generate(lambda inputs: inputs[0].upper(), *args)


def _fail(child: Job, args: tuple[Value, ...]) -> Value:
    child.input("memo")
    raise RuntimeError("private error details")


def _app(handler: Handler) -> Runtime:
    return Runtime(
        sources={
            "start": Document("begin", "v1", PUBLIC),
            "memo": Document("confidential text", "v2", Readers.of("staff-account")),
            "guide": Document("opening hours", "v3", PUBLIC),
        },
        routes={
            "news": Route(Readers.of("external-account")),
            "model": Route(PUBLIC, inference=True),
        },
        handlers={"task": handler},
        delegates={"edit": _edit, "fail": _fail},
        delegate_inputs={"fail": ("memo",)},
        policy_version="rules-v4",
    )


async def _review(job: Job) -> None:
    await job.dispatch(job.delegate("edit", job.input("memo")))


class ExplainApiTests(IsolatedAsyncioTestCase):
    async def test_event_identity_is_required(self) -> None:
        runtime = _app(_review)
        first = await runtime.run(PLAN)
        second = await runtime.run(PLAN)
        copy = replace(first.events[0])
        self.assertEqual(copy, first.events[0])
        for event in (copy, second.events[0]):
            with self.assertRaises(ValueError):
                explain(first, event)

    async def test_return_and_parallel_dispatch_edges_are_preserved(self) -> None:
        result = await _app(_review).run(PLAN)
        event = result.events[0]
        info = explain(result, event)
        self.assertEqual(
            (info.operation_id, info.operation, info.route), ("review", "dispatch", "news")
        )
        self.assertEqual((info.status, info.verdict), ("BLOCKED", Verdict.DENY))
        self.assertEqual(info.reasons, ("AUDIENCE_TOO_BROAD",))
        self.assertEqual(info.policy_version, "rules-v4")
        self.assertTrue(info.complete)
        memo = [p for p in info.paths if p.source_id == "memo"]
        self.assertEqual(
            [(p.input_index, p.kind) for p in memo], [(0, Kind.DATA), (1, Kind.CONTROL)]
        )
        for path in memo:
            self.assertEqual(path.version, "v2")
            self.assertEqual(path.operations[0], "source")
            self.assertEqual(path.operations[-1], "dispatch")
            self.assertIn("delegate", path.operations)
            self.assertIn(Kind.SPAWN, path.edges)
            self.assertEqual(len(path.operations), len(path.edges) + 1)
            # The child's final node is both the DATA and RETURN parent.
            self.assertEqual(path.edges[path.operations.index("return") - 1], Kind.RETURN)
            node = result.graph.get(event.node_id)
            for operation, kind in zip(path.operations[-2::-1], path.edges[::-1], strict=True):
                parents = {(e.kind, e.parent.operation): e.parent for e in node.parents}
                node = parents[kind, operation]
            self.assertEqual({root.source_id for root in node.evidence.roots}, {"memo"})

    async def test_failed_child_influences_control_only(self) -> None:
        async def handler(job: Job) -> None:
            public = job.input("guide")
            try:
                job.delegate("fail", grant_inputs=("memo",))
            except RuntimeError:
                await job.dispatch(public)

        result = await _app(handler).run(PLAN)
        info = explain(result, result.events[0])
        memo, = (p for p in info.paths if p.source_id == "memo")
        self.assertEqual(memo.kind, Kind.CONTROL)
        self.assertIn("worker_failed", memo.operations)
        self.assertIn(Kind.RETURN, memo.edges)
        self.assertNotIn("private error details", repr(info))

    async def test_missing_evidence_keeps_known_inputs(self) -> None:
        async def handler(job: Job) -> None:
            job.unknown()
            await job.dispatch(job.input("guide"))

        result = await _app(handler).run(PLAN)
        info = explain(result, result.events[0])
        self.assertFalse(info.complete)
        self.assertEqual(info.verdict, Verdict.UNKNOWN)
        self.assertEqual(info.reasons, ("INCOMPLETE_PROVENANCE",))
        self.assertEqual({p.source_id for p in info.paths}, {"guide", "start"})

    async def test_live_rights_are_not_inferred_from_read_time_metadata(self) -> None:
        async def handler(job: Job) -> None:
            job.input("guide")
            runtime.set_rights("guide", "v3", Readers.of("other-account"))
            await job.dispatch(job.input("guide"))

        runtime = _app(handler)
        result = await runtime.run(PLAN)
        runtime.set_rights("guide", "v3", PUBLIC)
        info = explain(result, result.events[0])
        self.assertEqual(info.verdict, Verdict.DENY)
        self.assertTrue(info.complete)
        self.assertEqual([p.source_id for p in info.paths], ["guide", "guide", "start"])
        for path in info.paths:
            self.assertNotIn("reasons", path.to_dict())
            self.assertNotIn("other-account", repr(path))

    async def test_inference_keeps_two_positions_for_the_same_argument(self) -> None:
        async def handler(job: Job) -> None:
            guide = job.input("guide")
            job.infer("model", lambda args: args[0], guide, guide)

        result = await _app(handler).run(PLAN)
        info = explain(result, result.events[0])
        self.assertEqual((info.operation, info.verdict), ("inference", Verdict.ALLOW))
        self.assertEqual(
            [(p.input_index, p.kind) for p in info.paths if p.source_id == "guide"],
            [(0, Kind.CONTEXT), (1, Kind.DATA), (2, Kind.DATA)],
        )

    async def test_stable_json_and_immutable_projection(self) -> None:
        runtime = _app(_review)
        first, second = await runtime.run(PLAN), await runtime.run(PLAN)
        info = explain(first, first.events[0])
        data = info.to_dict()
        encoded = json.dumps(data)
        self.assertEqual(encoded, json.dumps(explain(second, second.events[0]).to_dict()))
        for excluded in (
            "audience", "at_read", "staff-account", "external-account", "confidential text",
            "CONFIDENTIAL TEXT", first.run_id, first.events[0].node_id, first.events[0].attempt_id,
        ):
            self.assertNotIn(excluded, encoded)
        self.assertNotRegex(encoded, r"[a-f0-9]{32}")
        self.assertRaises(FrozenInstanceError, setattr, info, "complete", False)
        self.assertRaises(FrozenInstanceError, setattr, info.paths[0], "edges", ())
        data.clear()
        self.assertEqual(json.dumps(info.to_dict()), encoded)

    async def test_deep_diamonds_do_not_enumerate_all_paths(self) -> None:
        async def handler(job: Job) -> None:
            value = job.input("memo")
            for _ in range(600):
                value = job.generate(lambda args: args[0], value)
            await job.dispatch(value)

        result = await _app(handler).run(PLAN)
        info = explain(result, result.events[0])
        self.assertEqual(len(info.paths), 4)
        self.assertTrue(all(len(p.edges) > 1000 for p in info.paths))
