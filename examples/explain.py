"""Explain an actual blocked dispatch and verify an independent publication.

Run python -m examples.explain from the checkout after installing agent_ifc.
The output is for the trusted operator, never the public news channel.
"""

import asyncio

from agent_ifc import (
    Document,
    Job,
    JobSpec,
    Kind,
    Node,
    Plan,
    Readers,
    Result,
    Route,
    Runtime,
    SourceRef,
    Value,
    Verdict,
)

PRIVATE = SourceRef("applications", "v3", Readers.of("organizer"))
SCHEDULE = "Final at 18:00"
PLAN = Plan((
    JobSpec("review", "request", ("applications", "notice"), "review", "news", "desk", 0),
    JobSpec("release", "approved", ("schedule",), "publish", "news", "public"),
))


class EditorUnavailable(Exception):
    """Simulated failure inside the private workflow."""


async def review(job: Job) -> None:
    fallback = job.input("notice")
    draft = job.generate(lambda rows: f"Eligible: {rows[0]}", job.input("applications"))
    try:
        edited = job.delegate("editor", draft)
    except EditorUnavailable:
        # Even a public constant would reveal that the private editor failed.
        await job.dispatch(fallback)
        raise
    await job.dispatch(edited)


async def publish(job: Job) -> None:
    await asyncio.sleep(0)
    await job.dispatch(job.input("schedule"))


async def run(editor_down: bool) -> Result:
    def editor(child: Job, values: tuple[Value, ...]) -> Value:
        if editor_down:
            raise EditorUnavailable
        return child.generate(lambda rows: rows[0].replace("Eligible", "Approved"), *values)

    public = Readers.all()
    runtime = Runtime(
        sources={
            "applications": Document("synthetic-player", PRIVATE.version, PRIVATE.at_read),
            "notice": Document("Review delayed", "v1", public),
            "request": Document("Review", "v1", public),
            "approved": Document("Release schedule", "v1", public),
            "schedule": Document(SCHEDULE, "v7", public),
        },
        routes={"news": Route(public)},
        handlers={"review": review, "publish": publish},
        delegates={"editor": editor},
    )
    return await runtime.run(PLAN)


def _parent(node: Node, kind: Kind) -> Node:
    return next(edge.parent for edge in node.parents if edge.kind == kind)


def explain(result: Result) -> str:
    """Follow the return edge explicitly. A shorter path could skip the child."""
    blocked, = (e for e in result.events if e.status == "BLOCKED")
    if blocked.operation_id != "review" or blocked.decision.verdict != Verdict.DENY:
        raise RuntimeError("expected a blocked review")
    graph = result.graph
    effect = graph.get(blocked.node_id)
    state = _parent(effect, Kind.CONTROL)
    worker = _parent(state, Kind.RETURN)
    suffix = [effect.operation, state.operation]
    while not any(edge.kind == Kind.SPAWN for edge in worker.parents):
        suffix.append(worker.operation)
        worker = _parent(worker, Kind.CONTEXT)
    prefix = graph.path(worker, PRIVATE)
    if not prefix:
        raise RuntimeError("missing private dependency")
    path = [PRIVATE.source_id, *(graph.get(key).operation for key in prefix[1:]), *reversed(suffix)]

    delivery, = result.deliveries
    receipt, = result.receipts
    if (
        not result.report.ok or result.mismatches
        or delivery.operation_id != "release" or delivery.text != SCHEDULE
        or delivery.audience != Readers.all() or receipt.route != "news"
        or receipt.attempt_id != delivery.attempt_id
    ):
        raise RuntimeError("unexpected publication record")
    reason = ", ".join(blocked.decision.reasons)
    return (
        f"Review {blocked.decision.verdict} ({reason})\n"
        f"  {' -> '.join(path)}\n"
        f"  {receipt.route} confirmed {len(result.receipts)} publication ({SCHEDULE})"
    )


async def main() -> None:
    for down in (False, True):
        result = await run(down)
        if result.failures != (("review",) if down else ()):
            raise RuntimeError("unexpected job outcome")
        print("Editor unavailable" if down else "Editor available")
        print(explain(result))


if __name__ == "__main__":
    asyncio.run(main())
