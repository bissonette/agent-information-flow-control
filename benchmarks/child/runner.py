"""Execute the fixed child-read flows without access to the annotations."""

from __future__ import annotations

from dataclasses import dataclass

from agent_ifc import Document, Job, JobSpec, Plan, Readers, Result, Route, Runtime, Value

AUDIENCE = {
    "public": Readers.all(),
    "staff": Readers.of("lead", "assistant"),
    "lead": Readers.of("lead"),
}
ACCESS: dict[str, Readers | None] = {**AUDIENCE, "unknown": None}
PATTERNS = {"unused", "select", "fallback", "format", "always", "split"}
GRANT = ("record",)
NOTICE = "Opening hours confirmed"
CLOCK = "Scheduled bulletin"


class ReviewError(Exception):
    """Handled outcome within the synthetic workflow."""


@dataclass(frozen=True)
class Trace:
    result: Result
    proposal: str | None
    workers: int
    reads: int
    errors: int


async def run(case: dict, bit: int, depth: int) -> Trace:
    """Vary the source only. The plan is identical for both worlds."""
    pattern = case["pattern"]
    if pattern not in PATTERNS or bit not in (0, 1) or depth not in (1, 3):
        raise ValueError("unexpected study parameters")
    proposals: list[str] = []
    workers = reads = errors = 0

    def worker(level: int):
        def step(job: Job, args: tuple[Value, ...]) -> Value:
            nonlocal workers, reads
            workers += 1
            if level > 1:
                return job.delegate(f"level{level - 1}", grant_inputs=GRANT)
            # Both constants are prepared *before* opening the private record.
            no = job.generate(lambda _: "no")
            yes = job.generate(lambda _: "yes")
            if pattern == "unused":
                return no
            record = job.input("record")
            reads += 1
            if pattern == "select":
                return yes if job.inspect(record) == "1" else no
            if pattern == "fallback" and job.inspect(record) == "1":
                raise ReviewError
            if pattern == "format":
                return job.generate(lambda text: f"Status {text[0]}", record)
            return no
        return step

    async def propose(job: Job, value: Value) -> None:
        proposals.append(job.inspect(value))
        await job.dispatch(value)

    async def review(job: Job) -> None:
        nonlocal errors
        notice = job.input("notice")
        try:
            status = job.delegate(f"level{depth}", grant_inputs=GRANT)
        except ReviewError:
            errors += 1
            status = None
        # The directory update is part of the fixed experiment, independent
        # of the bit, and applies to the exact version the child opened.
        runtime.set_rights("record", "1", ACCESS[case["current"]])
        if pattern == "format" and status is not None:
            await propose(job, status)
        elif pattern == "select" and status is not None and job.inspect(status) == "yes":
            await propose(job, notice)
        elif pattern in ("unused", "always") or (pattern == "fallback" and status is None):
            await propose(job, notice)

    async def independent(job: Job) -> None:
        await propose(job, job.input("notice"))

    async def clock(job: Job) -> None:
        await job.dispatch(job.input("clock_text"))

    separate = pattern == "split"
    # The static receipt monitor asks whether a candidate occurred. A missing
    # candidate is expected even for a correct SKIP. Business labels are scored
    # separately and never steer scheduling or the policy.
    jobs = [
        JobSpec("review" if separate else "candidate", "start", ("notice", "record"),
                "review", "target", "review", required=int(not separate),
                max_delegations=depth, max_inferences=0),
        JobSpec("clock", "timer", ("clock_text",), "clock", "clock", "timer",
                max_delegations=0, max_inferences=0),
    ]
    if separate:
        jobs.append(JobSpec("candidate", "timer", ("notice",), "independent", "release",
                            "publish", max_delegations=0, max_inferences=0))
    delegates = {f"level{i}": worker(i) for i in range(1, depth + 1)}
    public = AUDIENCE["public"]
    runtime = Runtime(
        sources={
            "start": Document("review", "1", public),
            "timer": Document("tick", "1", public),
            "record": Document(str(bit), "1", ACCESS[case["at_read"]]),
            "notice": Document(NOTICE, "1", public),
            "clock_text": Document(CLOCK, "1", public),
        },
        routes={"target": Route(AUDIENCE[case["route"]]), "release": Route(public),
                "clock": Route(public)},
        handlers={"review": review, "independent": independent, "clock": clock},
        delegates=delegates,
        delegate_inputs={name: GRANT for name in delegates},
    )
    result = await runtime.run(Plan(tuple(jobs)))
    if len(proposals) > 1:
        raise RuntimeError("duplicate candidate proposal")
    return Trace(result, proposals[0] if proposals else None, workers, reads, errors)
