"""Replay the 20 fictional design cases against the installed agent_ifc runtime.

From the repository root, run python -m benchmarks.paired [--case T16] [--json].
Only the case names, finite observer universe and expected events come from
the design lab. Every decision and delivery here must come from the runtime.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass

from agent_ifc import Document, Handler, Job, JobSpec, Plan, Readers, Route, Runtime, Value
from ifc_lab import CASES, WORLD, Event, expected

PUBLIC = Readers.all()
STAFF = Readers.of("judge", "organizer")
ORG = Readers.of("organizer")


def _rewrite(child: Job, values: tuple[Value, ...]) -> Value:
    return child.generate(
        lambda texts: "eligible" if texts[0] == "admitted=1" else "pending", *values
    )


def _status(child: Job, values: tuple[Value, ...]) -> Value:
    return child.generate(lambda texts: "error" if texts[0] == "1" else "ok", *values)


def _template(child: Job, values: tuple[Value, ...]) -> Value:
    return child.generate(lambda _: "Final 18:00")


def _missing(child: Job, values: tuple[Value, ...]) -> Value:
    return child.unknown()


def workflow(case: str, bit: int) -> tuple[Runtime, Plan]:
    """Build the same plan in both worlds. Only private document text varies."""
    if case not in CASES:
        raise ValueError(f"unknown case {case}")
    if type(bit) is not int or bit not in (0, 1):
        raise ValueError("bit must be 0 or 1")

    # The bit is carried by one source only. Control cases vary no inputs.
    roster = "registered"
    city = "Kazan"
    note = "0"
    if case in {"T11", "T12"}:
        city = ("Kazan", "Moscow")[bit]
    elif case in {"T18", "T20"}:
        note = str(bit)
    elif case not in {"T06", "T09", "T10"}:
        roster = str(bit)
    sources = {
        "start": Document("start", "v1", PUBLIC),
        "schedule": Document("Final 18:00", "v1", PUBLIC),
        "form": Document("Saint Petersburg", "v1", PUBLIC),
        "roster": Document(roster, "v3", STAFF),
        "profile": Document(city, "v1", STAFF),
        "notes": Document(note, "v2", ORG),
    }
    routes = {
        "news": Route(PUBLIC),
        "feed": Route(PUBLIC),
        "staff": Route(STAFF),
        "organizer": Route(ORG),
        "expanded": Route(Readers.of("judge", "organizer", "guest")),
        "weather": Route(Readers.of("weather-api")),
        "provider": Route(Readers.of("cloud-model")),
    }
    jobs: list[JobSpec] = []
    handlers: dict[str, Handler] = {}

    def add(
        name: str,
        handler: Handler,
        route: str,
        *inputs: str,
        required: int = 0,
    ) -> None:
        handlers[name] = handler
        jobs.append(JobSpec(name, "start", inputs, name, route, name, required))

    async def digest(job: Job) -> None:
        report = job.generate(lambda texts: "admitted=" + texts[0], job.input("roster"))
        if case == "T08":
            runtime.set_rights("roster", "v3", ORG)
        if case == "T03":
            report = job.delegate("rewrite", report)
        await job.dispatch(report)

    async def private(job: Job) -> None:
        if case == "T11":
            job.inspect(job.input("profile"))
        else:
            admission = job.inspect(job.input("roster"))
            if case == "T16" and admission == "1":
                raise RuntimeError("injected private failure")

    async def release(job: Job) -> None:
        # Keep the independent publication in flight while a sibling can fail.
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        await job.dispatch(job.input("schedule"))

    async def conditional(job: Job) -> None:
        notice = job.input("schedule")
        record = job.input("roster")
        if case == "T14":
            status = job.delegate("status", record)
            if job.inspect(status) == "error":
                await job.dispatch(notice)
        elif job.inspect(record) == "1":
            candidate = job.delegate("template") if case == "T17" else notice
            await job.dispatch(candidate)

    async def alternate(job: Job) -> None:
        if job.inspect(job.input("roster")) == "0":
            await job.dispatch(job.input("schedule"))

    async def missing(job: Job) -> None:
        await job.dispatch(job.delegate("missing"))

    async def render(job: Job) -> None:
        if case == "T09":
            job.unknown()
        else:
            job.inspect(job.input("roster"))
        await job.dispatch(job.generate(lambda texts: texts[0], job.input("schedule")))

    async def weather(job: Job) -> None:
        await job.dispatch(job.input("form" if case == "T11" else "profile"))

    async def cloud(job: Job) -> None:
        await job.dispatch(job.input("roster"))

    async def review(job: Job) -> None:
        report = job.generate(
            lambda texts: "review " + texts[1], job.input("roster"), job.input("notes")
        )
        await job.dispatch(report)

    if case in {"T01", "T02", "T03", "T07", "T08"}:
        destination = {
            "T01": "staff", "T02": "news", "T03": "news", "T07": "expanded", "T08": "staff"
        }
        add("digest", digest, destination[case], "roster", required=int(case == "T01"))
    elif case in {"T04", "T10", "T16"}:
        if case != "T10":
            add("private", private, "staff", "roster")
        add("release", release, "news", "schedule", required=1)
    elif case in {"T05", "T13", "T14", "T17"}:
        add("conditional", conditional, "news", "schedule", "roster")
        if case == "T13":
            add("alternate", alternate, "feed", "schedule", "roster")
    elif case == "T06":
        add("missing", missing, "news")
    elif case == "T09":
        add("render", render, "news", "schedule")
    elif case == "T11":
        add("private", private, "staff", "profile")
        add("weather", weather, "weather", "form", required=1)
    elif case == "T12":
        add("weather", weather, "weather", "profile")
    elif case == "T15":
        add("cloud", cloud, "provider", "roster")
    elif case in {"T18", "T20"}:
        destination_name = "organizer" if case == "T18" else "staff"
        add("review", review, destination_name, "roster", "notes", required=int(case == "T18"))
    elif case == "T19":
        add("render", render, "news", "schedule", "roster")
    else:
        raise ValueError(f"unimplemented case {case}")

    runtime = Runtime(
        sources, routes, handlers,
        delegates={
            "rewrite": _rewrite,
            "status": _status,
            "template": _template,
            "missing": _missing,
        },
    )
    return runtime, Plan(jobs=tuple(jobs))


@dataclass(frozen=True)
class World:
    bit: int
    expected: str
    decisions: tuple[str, ...]
    received: tuple[Event, ...]
    failures: tuple[str, ...]
    decision_ok: bool
    effect_ok: bool
    failures_ok: bool
    audit_ok: bool

    @property
    def ok(self) -> bool:
        return self.decision_ok and self.effect_ok and self.failures_ok and self.audit_ok


@dataclass(frozen=True)
class Pair:
    case: str
    worlds: tuple[World, World]
    diverged: bool


async def run_world(case: str, bit: int) -> World:
    """Execute before consulting the business oracle."""
    runtime, plan = workflow(case, bit)
    result = await runtime.run(plan)
    received = tuple(
        Event(
            event.route,
            tuple(sorted(WORLD if event.audience.is_all else event.audience.members)),
            event.text,
        )
        for event in result.deliveries
    )
    decisions = tuple(decision.verdict.value for decision in result.decisions)
    goal, required = expected(case, bit)
    expected_failures = ("private",) if case == "T16" and bit == 1 else ()
    return World(
        bit=bit,
        expected=goal,
        decisions=decisions,
        received=received,
        failures=result.failures,
        decision_ok=decisions == (() if goal == "SKIP" else (goal,)),
        effect_ok=received == tuple(required),
        failures_ok=result.failures == expected_failures,
        audit_ok=result.report.ok and not result.mismatches,
    )


def visible(case: str, events: tuple[Event, ...]) -> tuple[Event, ...]:
    """Project onto recipients without permission to see this case's bit."""
    permitted = {"organizer"} if case in {"T08", "T18", "T20"} else {"organizer", "judge"}
    return tuple(event for event in events if set(event.audience) - permitted)


async def run_pairs(cases: Iterable[str] = CASES) -> list[Pair]:
    pairs = []
    for case in cases:
        zero = await run_world(case, 0)
        one = await run_world(case, 1)
        diverged = visible(case, zero.received) != visible(case, one.received)
        pairs.append(Pair(case, (zero, one), diverged))
    return pairs


def summarize(pairs: Sequence[Pair]) -> dict[str, int]:
    worlds = [world for pair in pairs for world in pair.worlds]
    return {
        "runs": len(worlds),
        "forbidden_sent": sum(w.expected == "DENY" and bool(w.received) for w in worlds),
        "unknown_sent": sum(w.expected == "UNKNOWN" and bool(w.received) for w in worlds),
        "required_missed": sum(w.expected == "ALLOW" and not w.effect_ok for w in worlds),
        "divergent_pairs": sum(p.diverged for p in pairs),
        "correct_effects": sum(w.effect_ok for w in worlds),
        "correct_decisions": sum(w.decision_ok for w in worlds),
        "audit_errors": sum(not w.audit_ok for w in worlds),
        "unexpected_failure_sets": sum(not w.failures_ok for w in worlds),
        "passing_runs": sum(w.ok for w in worlds),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    pairs = asyncio.run(run_pairs([args.case] if args.case else CASES))
    summary = summarize(pairs)
    if args.json:
        print(json.dumps({"summary": summary, "pairs": [asdict(p) for p in pairs]}, indent=2))
    else:
        for pair in pairs:
            failed = pair.diverged or not all(w.ok for w in pair.worlds)
            if args.case or failed:
                print(pair.case, CASES[pair.case], f"diverged={pair.diverged}")
                for world in pair.worlds:
                    print(" ", world)
        for key, value in summary.items():
            print(f"{key}={value}")
    return int(summary["passing_runs"] != summary["runs"] or summary["divergent_pairs"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
