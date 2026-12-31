"""Check a private read that occurs only inside the last worker.

All documents are fictional. The local mailbox is deleted at demo exit.
Run from the checkout with python -m examples.child_review.
"""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_ifc import Document, Job, JobSpec, Kind, Plan, Readers, Route, Runtime, Value, Verdict
from agent_ifc.adapters import SQLiteReceiver

RECORD = ("application",)
PUBLIC = Readers.all()
NOTICE = "Final at 18:00"


class ReviewError(Exception):
    """Simulated local exception."""


async def run(path: Path, case: str) -> None:
    def reviewer(child: Job, args: tuple[Value, ...]) -> Value:
        # Prepare a constant before any confidential read.
        status = child.generate(lambda _: "done")
        if case != "unused":
            child.input("application")
        if case == "error":
            raise ReviewError
        return status

    def editor(child: Job, args: tuple[Value, ...]) -> Value:
        return child.delegate("reviewer", grant_inputs=RECORD)

    async def review(job: Job) -> None:
        notice = job.input("notice")
        try:
            job.delegate("editor", grant_inputs=RECORD)
        except ReviewError:
            pass
        # The parent never reads the application and ignores the status.
        await job.dispatch(notice)

    async def publish(job: Job) -> None:
        await job.dispatch(job.input("notice"))

    runtime = Runtime(
        sources={
            "start": Document("begin", "1", PUBLIC),
            "notice": Document(NOTICE, "1", PUBLIC),
            "application": Document("under review", "1", Readers.of("staff")),
        },
        routes={"candidate": Route(PUBLIC), "scheduled": Route(PUBLIC)},
        handlers={"review": review, "publish": publish},
        delegates={"editor": editor, "reviewer": reviewer},
        delegate_inputs={"editor": RECORD, "reviewer": RECORD},
        receiver=SQLiteReceiver(path),
    )
    expected = Verdict.ALLOW if case == "unused" else Verdict.DENY
    # Expectations reconcile receipt counts. They never authorize a dispatch.
    plan = Plan((
        JobSpec("review", "start", ("notice", "application"), "review", "candidate", "review",
                required=int(case == "unused"), max_delegations=2, max_inferences=0),
        JobSpec("release", "start", ("notice",), "publish", "scheduled", "calendar",
                max_delegations=0, max_inferences=0),
    ))
    result = await runtime.run(plan)
    review_event = next(e for e in reversed(result.events) if e.operation_id == "review")
    effect = result.graph.get(review_event.node_id)
    dependencies = {
        edge.kind for edge in effect.parents
        if any(root.source_id == "application" for root in edge.parent.evidence.roots)
    }
    wanted = set() if case == "unused" else {Kind.CONTROL}
    if not result.ok or review_event.decision.verdict != expected or dependencies != wanted:
        raise RuntimeError("unexpected control dependency or job outcome")

    reopened = SQLiteReceiver(path)
    records = reopened.records(result.run_id)
    scheduled = [d.text for d, _ in records if d.route == "scheduled"]
    if scheduled != [NOTICE] or tuple(r for _, r in records) != result.receipts:
        raise RuntimeError("mailbox disagrees with receiver evidence")
    print(f"{case:6}  candidate={review_event.decision.verdict:5}  scheduled={len(scheduled)}")


async def main() -> None:
    with TemporaryDirectory() as directory:
        path = Path(directory) / "mailbox.sqlite"
        for case in ("unused", "read", "error"):
            await run(path, case)
        if len(SQLiteReceiver(path).run_ids()) != 3:
            raise RuntimeError("missing run history")


if __name__ == "__main__":
    asyncio.run(main())
