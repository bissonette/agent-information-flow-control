"""Recover a public schedule and recheck a pending private delivery.

Run python -m examples.recovery from the checkout. Only a disposable child
process exits abruptly. Its SQLite file lives in a temporary directory.
"""

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_ifc import Document, Job, JobSpec, Plan, Readers, Route, Runtime, Verdict
from agent_ifc.adapters import JobState, SQLiteWorkflow, WorkflowReport

KEY = "schedule-1"
CHILD = __name__ == "__main__" and sys.argv[1:] == ["--crash"]
PUBLIC = Readers.all()
STAFF = Readers.of("lead", "editor")
PLAN = Plan((
    JobSpec("release", "timer", ("notice",), "publish", "news", "calendar", max_inferences=0),
    JobSpec("review", "request", ("notes",), "review", "desk", "private",
            required=0, max_inferences=0),
))


async def publish(job: Job) -> None:
    decision = await job.dispatch(job.input("notice"))
    if CHILD and decision.verdict == Verdict.ALLOW:
        # SQLite has the receipt. The handler never reports completion.
        os._exit(17)


async def review(job: Job) -> None:
    await job.dispatch(job.input("notes"))


def build_runtime() -> Runtime:
    return Runtime(
        sources={
            "timer": Document("tick", "1", PUBLIC),
            "notice": Document("Final at 18:00", "1", PUBLIC),
            "request": Document("review", "1", STAFF),
            "notes": Document("Fictional application", "1", STAFF),
        },
        routes={"news": Route(PUBLIC), "desk": Route(STAFF)},
        handlers={"publish": publish, "review": review},
    )


def check(stage: str, result: WorkflowReport, expected: JobState) -> None:
    release, review_job = result.jobs
    if (
        release.state != JobState.COMMITTED or review_job.state != expected
        or result.receipts != (release.receipt,) or release.receipt is None
        or not result.report.ok or result.ok
    ):
        raise RuntimeError("expected one receipt and an unconfirmed handler completion")
    print(f"{stage:<8}  release={release.state}  review={review_job.state}  "
          f"receipts={len(result.receipts)}")


async def recover(path: Path) -> None:
    store = SQLiteWorkflow(path, domain="tournament")
    before = store.inspect(KEY)
    check("reopened", before, JobState.PENDING)
    runtime = build_runtime()
    runtime.set_rights("notes", "1", Readers.of("lead"))
    for stage in ("resumed", "repeated"):
        result = await store.resume(runtime, PLAN, key=KEY, revision="v1")
        check(stage, result, JobState.DENIED)
        if result.receipts != before.receipts:
            raise RuntimeError("the schedule receipt changed")


def main() -> None:
    if CHILD:
        path = Path(os.environ["_IFC_DEMO_DIR"]) / "mailbox.sqlite"
        if path.exists():
            raise RuntimeError("expected an unused demonstration path")
        store = SQLiteWorkflow(path, domain="tournament")
        asyncio.run(store.start(build_runtime(), PLAN, key=KEY, revision="v1"))
        raise RuntimeError("the simulated crash did not occur")
    with TemporaryDirectory() as directory:
        child = subprocess.run(
            [sys.executable, "-m", "examples.recovery", "--crash"],
            env={**os.environ, "_IFC_DEMO_DIR": directory}, timeout=30, check=False,
        )
        if child.returncode != 17:
            raise RuntimeError("unexpected child exit")
        asyncio.run(recover(Path(directory) / "mailbox.sqlite"))


if __name__ == "__main__":
    main()
