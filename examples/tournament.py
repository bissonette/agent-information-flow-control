"""Run an independent announcement next to a private review."""

import asyncio
from pathlib import Path

from agent_ifc import Document, Job, Plan, Readers, Route, Runtime, Value

PUBLIC = Readers.all()
STAFF = Readers.of("organizer", "judge")


def editor(job: Job, values: tuple[Value, ...]) -> Value:
    return job.generate(lambda inputs: inputs[0].strip(), *values)


async def review(job: Job) -> None:
    report = job.generate(lambda texts: f"Eligible: {texts[0]}", job.input("applications"))
    await job.dispatch(job.delegate("editor", report))


async def publish(job: Job) -> None:
    await job.dispatch(job.input("schedule"))


async def conditional(job: Job) -> None:
    notice = job.input("schedule")
    if job.inspect(job.input("applications")) == "yes":
        await job.dispatch(notice)


async def main() -> None:
    plan = Plan.from_toml(Path(__file__).with_suffix(".toml").read_text(encoding="utf-8"))
    runtime = Runtime(
        sources={
            "request": Document("review", "1", PUBLIC),
            "release": Document("approved", "1", PUBLIC),
            "schedule": Document("Final at 18:00", "7", PUBLIC),
            "applications": Document("yes", "3", STAFF),
        },
        routes={"staff": Route(STAFF), "news": Route(PUBLIC)},
        handlers={"review": review, "publish": publish, "conditional": conditional},
        delegates={"editor": editor},
    )
    result = await runtime.run(plan)
    for event in result.events:
        if event.status != "PREPARED":
            print(event.operation_id, event.decision.verdict, event.status)
    print("Confirmed deliveries:", len(result.receipts))
    if not result.ok or len(result.receipts) != 2:
        raise SystemExit("Unexpected delivery record")


if __name__ == "__main__":
    asyncio.run(main())
