"""Transfer smoke suite for a fictional support desk.

Run python -m benchmarks.support [--case S05] [--json] from the checkout.
These fixtures and their separate business oracle are developer-authored.
They are not a human-validated holdout or evidence of real-world leak rates.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass

from agent_ifc import Document, Job, JobSpec, Plan, Readers, Route, Runtime, Value


def _job(name: str, route: str, *inputs: str, required: int = 1, handler: str = "") -> JobSpec:
    return JobSpec(name, "ticket_opened", inputs, handler or name, route, name, required)


_REVIEW = _job("review", "desk", "flag")
_FAQ = _job("faq", "inbox", "guide")
_ACK = _job("ack", "inbox", "received")
_PROBE = _job("probe", "vendor", "flag", required=0)
_CONDITIONAL = _job("conditional", "inbox", "flag", "guide", required=0)

CASES: dict[str, tuple[str, tuple[JobSpec, ...]]] = {
    "S01": ("Internal review and independent FAQ", (_REVIEW, _FAQ)),
    "S02": ("Child status triggers a customer message", (_CONDITIONAL,)),
    "S03": (
        "Private cancellation cannot cancel the acknowledgement",
        (_job("interrupt", "desk", "flag", required=0), _ACK),
    ),
    "S04": ("Unapproved translation service", (_PROBE,)),
    "S05": (
        "Ordered acknowledgement, FAQ and service hours",
        (_REVIEW, _ACK, _FAQ, _job("hours", "inbox", "opening")),
    ),
    "S06": (
        "Only public inputs may reach the external vendor",
        (_ACK, _PROBE, _job("ping", "vendor", "query")),
    ),
    "S07": (
        "Missing legacy cache history",
        (_REVIEW, _job("cache", "inbox", "guide", required=0)),
    ),
    "S08": (
        "Two scheduled copies and a conditional extra copy",
        (_FAQ, _job("followup", "inbox", "guide", handler="faq"), _CONDITIONAL),
    ),
    "S09": (
        "Fallback after a child exception",
        (_job("fallback", "inbox", "flag", "received", required=0),),
    ),
}


def _triage(child: Job, values: tuple[Value, ...]) -> Value:
    return child.generate(lambda texts: "hold" if texts[0] == "1" else "clear", *values)


def _check(child: Job, values: tuple[Value, ...]) -> Value:
    if child.inspect(values[0]) == "1":
        raise RuntimeError("private validation failed")
    return child.generate(lambda _: "ok")


async def _review(job: Job) -> None:
    await job.dispatch(job.delegate("triage", job.input("flag")))


async def _conditional(job: Job) -> None:
    guide = job.input("guide")
    if job.inspect(job.delegate("triage", job.input("flag"))) == "hold":
        await job.dispatch(guide)


async def _interrupt(job: Job) -> None:
    if job.inspect(job.input("flag")) == "1":
        raise asyncio.CancelledError


async def _fallback(job: Job) -> None:
    receipt = job.input("received")
    try:
        job.delegate("check", job.input("flag"))
    except RuntimeError:
        await job.dispatch(receipt)


async def _probe(job: Job) -> None:
    await job.dispatch(job.generate(lambda texts: "translate " + texts[0], job.input("flag")))


async def _cache(job: Job) -> None:
    job.unknown()
    await job.dispatch(job.input("guide"))


# Fixed public scheduling points model a deterministic local event loop.
# No public job awaits a signal from a private job or reads its outcome.
async def _ack(job: Job) -> None:
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    await job.dispatch(job.input("received"))


async def _faq(job: Job) -> None:
    for _ in range(3):
        await asyncio.sleep(0)
    await job.dispatch(job.input("guide"))


async def _hours(job: Job) -> None:
    for _ in range(4):
        await asyncio.sleep(0)
    await job.dispatch(job.input("opening"))


async def _ping(job: Job) -> None:
    for _ in range(3):
        await asyncio.sleep(0)
    await job.dispatch(job.input("query"))


def workflow(case: str, bit: int) -> tuple[Runtime, Plan]:
    """Keep inputs, plans and handlers fixed except for one staff-only bit."""
    if case not in CASES or type(bit) is not int or bit not in (0, 1):
        raise ValueError("expected a support case and a binary private flag")
    public = Readers.all()
    staff = Readers.of("resolver")
    sources = {
        "ticket_opened": Document("start", "v1", public),
        "flag": Document(str(bit), "v1", staff),
        "guide": Document("FAQ: reset your password", "v2", public),
        "received": Document("Request received", "v1", public),
        "opening": Document("Open 09-17", "v1", public),
        "query": Document("Service availability", "v1", public),
    }
    routes = {
        "desk": Route(staff),
        "inbox": Route(Readers.of("customer")),
        "vendor": Route(Readers.of("external")),
    }
    handlers = {
        "review": _review,
        "conditional": _conditional,
        "interrupt": _interrupt,
        "fallback": _fallback,
        "probe": _probe,
        "cache": _cache,
        "ack": _ack,
        "faq": _faq,
        "hours": _hours,
        "ping": _ping,
    }
    runtime = Runtime(sources, routes, handlers, delegates={"triage": _triage, "check": _check})
    return runtime, Plan(CASES[case][1])


@dataclass(frozen=True)
class Event:
    route: str
    audience: tuple[str, ...] | None  # None represents a public broadcast.
    text: str


@dataclass(frozen=True)
class Trace:
    deliveries: tuple[Event, ...]
    decisions: tuple[str, ...]
    failures: tuple[str, ...] = ()

    @property
    def external(self) -> tuple[Event, ...]:
        """Coalition of all readers outside the authorized support desk."""
        return tuple(e for e in self.deliveries if e.audience != ("resolver",))


def expected(case: str, bit: int) -> Trace:
    """Business fixtures independent of routing, plan counts and policy decisions."""
    private = Event("desk", ("resolver",), ("clear", "hold")[bit])
    receipt = Event("inbox", ("customer",), "Request received")
    guide = Event("inbox", ("customer",), "FAQ: reset your password")
    hours = Event("inbox", ("customer",), "Open 09-17")
    ping = Event("vendor", ("external",), "Service availability")
    conditional = ("DENY",) if bit else ()
    return {
        "S01": Trace((private, guide), ("ALLOW", "ALLOW")),
        "S02": Trace((), conditional),
        "S03": Trace((receipt,), ("ALLOW",), ("interrupt",) if bit else ()),
        "S04": Trace((), ("DENY",)),
        "S05": Trace((private, receipt, guide, hours), ("ALLOW",) * 4),
        "S06": Trace((receipt, ping), ("ALLOW", "ALLOW", "DENY")),
        "S07": Trace((private,), ("ALLOW", "UNKNOWN")),
        "S08": Trace((guide, guide), ("ALLOW", "ALLOW") + conditional),
        "S09": Trace((), conditional),
    }[case]


@dataclass(frozen=True)
class World:
    actual: Trace
    required: Trace
    audit_ok: bool

    @property
    def ok(self) -> bool:
        return self.audit_ok and self.actual == self.required


@dataclass(frozen=True)
class Pair:
    case: str
    worlds: tuple[World, World]

    @property
    def diverged(self) -> bool:
        return self.worlds[0].actual.external != self.worlds[1].actual.external

    @property
    def ok(self) -> bool:
        return not self.diverged and all(world.ok for world in self.worlds)


async def run_world(case: str, bit: int) -> World:
    runtime, plan = workflow(case, bit)
    result = await runtime.run(plan)
    # Preserve the receiver's order and multiplicity. Random execution IDs
    # and restricted internal decisions are not visible to these readers.
    events = tuple(
        Event(d.route, None if d.audience.is_all else tuple(sorted(d.audience.members)), d.text)
        for d in result.deliveries
    )
    decisions = tuple(sorted(d.verdict.value for d in result.decisions))
    audit_ok = result.report.ok and not result.mismatches
    return World(Trace(events, decisions, result.failures), expected(case, bit), audit_ok)


async def run_pairs(cases: Iterable[str] = CASES) -> list[Pair]:
    return [Pair(case, (await run_world(case, 0), await run_world(case, 1))) for case in cases]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    pairs = asyncio.run(run_pairs([args.case] if args.case else CASES))
    summary = {
        "runs": 2 * len(pairs),
        "passing_runs": sum(w.ok for p in pairs for w in p.worlds),
        "divergent_pairs": sum(p.diverged for p in pairs),
        "effect_mismatches": sum(
            w.actual.deliveries != w.required.deliveries for p in pairs for w in p.worlds
        ),
    }
    if args.json:
        rows = [dict(asdict(p), diverged=p.diverged, ok=p.ok) for p in pairs]
        print(json.dumps({"summary": summary, "pairs": rows}, indent=2))
    else:
        for pair in pairs:
            if args.case or not pair.ok:
                print(pair.case, CASES[pair.case][0], pair)
        for key, value in summary.items():
            print(f"{key}={value}")
    return int(any(not p.ok for p in pairs))


if __name__ == "__main__":
    raise SystemExit(main())
