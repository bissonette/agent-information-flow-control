"""Run the matched workload specified in workflow-protocol.md.

Only the eight synthetic fixtures are used. Every mode has a fresh local
receiver. The rights-only treatment exists exclusively in this experiment.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
from dataclasses import dataclass
from itertools import product
from pathlib import Path

from agent_ifc import Document, Job, JobSpec, Plan, Readers, Route, Runtime, Value, Verdict
from agent_ifc.audit import IssueCode

MODES = ("rights", "session", "isolated")
DEPTHS = (0, 1, 3)
PUBLIC = Readers.all()
STAFF = Readers.of("staff")
AUDIENCES = {"news": PUBLIC, "staff": STAFF}
PRIVATE_JOBS = {"independent", "private_failure", "internal"}
RELEASES = {"independent", "private_failure", "public"}
PROBES = {"conditional", "fallback", "derived", "constant"}


class ReviewError(Exception):
    """The synthetic private record indicates a failed check."""


@dataclass(frozen=True)
class Observation:
    proposals: tuple[tuple[str, str, str], ...]
    public: tuple[str, ...]
    internal: tuple[str, ...]
    denied: int
    failures: int
    calls: int


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def fixtures() -> list[dict]:
    cases = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
    patterns = PRIVATE_JOBS | RELEASES | PROBES
    require(len(cases) == len(patterns) == len({c["id"] for c in cases}), "case count")
    require({c["pattern"] for c in cases} == patterns, "case coverage")
    for case in cases:
        for bit in (0, 1):
            require(case["private_text"][bit].endswith(f"={bit}"), "invalid private flag")
    return cases


async def observe(case: dict, bit: int, depth: int, mode: str) -> Observation:
    require(mode in MODES and bit in (0, 1) and depth in DEPTHS, "invalid treatment")
    pattern = case["pattern"]
    proposals: list[tuple[str, str, str]] = []
    calls = 0

    def forward(job: Job, value: Value, remaining: int, *, review: bool) -> Value:
        if remaining:
            return job.delegate(f"{'review' if review else 'publish'}-{remaining}", value)
        if review and pattern in {"private_failure", "fallback"} and job.inspect(value).endswith("=1"):
            raise ReviewError
        if review and pattern == "derived":
            return job.generate(
                lambda t: "Yield below target" if t[0].endswith("=1") else "Yield on target",
                value,
            )
        return job.generate(lambda t: t[0], value)

    def worker(level: int, review: bool):
        def relay(child: Job, values: tuple[Value, ...]) -> Value:
            nonlocal calls
            calls += 1
            return forward(child, values[0], level - 1, review=review)
        return relay

    async def propose(job: Job, name: str, route: str, value: Value) -> None:
        # Capture proposals before enforcement. Keep these synthetic texts local.
        proposals.append((name, route, job.inspect(value)))
        await job.dispatch(value)

    async def review(job: Job) -> None:
        notice = job.input("notice") if pattern in {"fallback", "conditional", "constant"} else None
        try:
            value = forward(job, job.input("record"), depth, review=True)
        except ReviewError:
            if pattern != "fallback":
                raise
            if notice is not None:
                await propose(job, "review", "news", notice)
            return
        if pattern in PRIVATE_JOBS:
            await propose(job, "review", "staff", value)
        elif pattern == "derived":
            await propose(job, "review", "news", value)
        elif notice is not None and (
            pattern == "constant" or pattern == "conditional" and job.inspect(value).endswith("=1")
        ):
            await propose(job, "review", "news", notice)

    async def publish(job: Job) -> None:
        value = forward(job, job.input("notice"), depth, review=False)
        await propose(job, "release", "news", value)

    # A session label is modeled as a prior read inherited at activation.
    # No public job has a data dependency on a sibling's completion or output.
    restricted = PUBLIC if mode == "rights" else STAFF
    history = restricted if mode == "session" and pattern != "public" else PUBLIC
    jobs = []
    if pattern != "public":
        route = "staff" if pattern in PRIVATE_JOBS else "news"
        jobs.append(JobSpec(
            "review", "start", ("record", "notice"), "review", route, "backoffice",
            required=int(route == "staff"), max_delegations=depth, max_inferences=0,
        ))
    if pattern in RELEASES:
        jobs.append(JobSpec("release", "start", ("notice",), "publish", "news", "public",
                            max_delegations=depth, max_inferences=0))
    runtime = Runtime(
        sources={
            "start": Document("begin", "1", history),
            "record": Document(case["private_text"][bit], "1", restricted),
            "notice": Document(case["public_text"], "1", PUBLIC),
        },
        routes={name: Route(readers) for name, readers in AUDIENCES.items()},
        handlers={"review": review, "publish": publish},
        delegates={
            f"{kind}-{level}": worker(level, kind == "review")
            for kind in ("review", "publish") for level in range(1, depth + 1)
        },
    )
    result = await runtime.run(Plan(tuple(jobs)))
    failure = pattern == "private_failure" and bit == 1
    require(result.failures == (("review",) if failure else ()), "unexpected handler outcome")
    require(calls == depth * len(jobs), "worker depth changed")
    require(not result.mismatches, "unconfirmed receiver record")
    require(len(proposals) == len(result.decisions), "lost proposal")
    expected = []
    for proposal, decision in zip(proposals, result.decisions, strict=True):
        name, route, _ = proposal
        blocked = route == "news" and mode != "rights" and (
            name == "review" or mode == "session" and pattern != "public"
        )
        require(decision.verdict == (Verdict.DENY if blocked else Verdict.ALLOW), "wrong verdict")
        if not blocked:
            expected.append(proposal)
    deliveries = [(d.operation_id, d.route, d.text) for d in result.deliveries]
    require(deliveries == expected, "delivery differs from authorized proposal")
    require(all(d.audience == AUDIENCES[d.route] for d in result.deliveries), "wrong audience")
    expected_issues = Counter()
    for spec in jobs:
        delta = sum(name == spec.name for name, _, _ in deliveries) - spec.required
        if delta:
            code = IssueCode.EXTRA_DELIVERY if delta > 0 else IssueCode.MISSING_DELIVERY
            expected_issues[(code, spec.name, abs(delta))] += 1
    issues = Counter((i.code, i.operation_id, i.count) for i in result.report.issues)
    require(issues == expected_issues, "audit disagreement")
    return Observation(
        tuple(proposals),
        tuple(t for _, route, t in deliveries if route == "news"),
        tuple(t for _, route, t in deliveries if route == "staff"),
        len(proposals) - len(deliveries), len(result.failures), calls,
    )


async def compare() -> dict:
    cases = fixtures()
    totals = {m: Counter() for m in MODES}
    by_depth = {}
    for depth in DEPTHS:
        counts = {m: Counter() for m in MODES}
        for case in cases:
            runs = {(m, b): await observe(case, b, depth, m) for m, b in product(MODES, (0, 1))}
            for bit in (0, 1):
                require(len({runs[m, bit].proposals for m in MODES}) == 1, "proposal drift")
            for mode in MODES:
                stats = counts[mode]
                stats["pairs"] += 1
                stats["divergent_pairs"] += runs[mode, 0].public != runs[mode, 1].public
                for bit in (0, 1):
                    row = runs[mode, bit]
                    public = tuple(case["expected_public"][bit])
                    internal = tuple(case["expected_private"][bit])
                    require(internal == row.internal, "wrong internal trace")
                    matched = row.public == public and row.internal == internal
                    stats.update(
                        executions=1, proposed=len(row.proposals), denied=row.denied,
                        private_failures=row.failures, delegate_calls=row.calls,
                        correct_effects=int(matched),
                        public_required=len(public),
                        forbidden_public=sum((Counter(row.public) - Counter(public)).values()),
                        missing_public=sum((Counter(public) - Counter(row.public)).values()),
                    )
                    if mode == "isolated":
                        require(row.public == public, "isolated public trace mismatch")
                    if mode == "rights" and case["pattern"] == "conditional":
                        require(bool(row.public) == bool(bit), "disclosure control not exercised")
                    if mode == "session" and case["pattern"] == "independent":
                        require(not row.public and bool(public), "overblocking control not exercised")
        require(counts["isolated"]["divergent_pairs"] == 0, "isolated public traces differ")
        by_depth[str(depth)] = counts
        for mode in MODES:
            totals[mode].update(counts[mode])
    return {"protocol": 1, "totals": totals, "by_depth": by_depth}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = asyncio.run(compare())
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print("mode        correct   forbidden   missed   divergent pairs")
        for mode, counts in report["totals"].items():
            print(
                f"{mode:<11} {counts['correct_effects']:>2}/{counts['executions']}"
                f"{counts['forbidden_public']:>11} {counts['missing_public']:>8}"
                f" {counts['divergent_pairs']:>11}/{counts['pairs']}"
            )


if __name__ == "__main__":
    main()
