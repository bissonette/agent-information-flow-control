"""Local ALLOW-path latency for deterministic synthetic text workflows.

Each sample is a single operation. Fixtures and correctness checks are outside
the timed intervals. The first source also triggers the job, so it contributes
one distinct root. The event loop is reused. No network or model calls occur.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from time import perf_counter_ns

from agent_ifc import (
    Document,
    Edge,
    Graph,
    Job,
    JobSpec,
    Kind,
    Plan,
    Readers,
    Route,
    Runtime,
    Snapshot,
    Verdict,
    decide,
)
from agent_ifc.gateway import Directory

ROOT_COUNTS = (1, 8, 32, 128)
SCOPES = {
    "decide": "Pure policy on a prebuilt immutable snapshot.",
    "snapshot_and_decide": (
        "Directory.check with cached provenance, current rights lookup, scope, snapshot and policy."
    ),
    "plain_python": (
        "One asyncio task, timeout, local reads, text join and list append. No IFC or receipts."
    ),
    "runtime": (
        "Runtime.run with plan validation, task, reads, provenance, text join, two policy "
        "checks, in-memory delivery, receipts and reconciliation."
    ),
}
COMPARISON = (
    "The two workflows produce the same message. Their difference includes scheduling, "
    "enforcement, bookkeeping and different receivers. It cannot isolate policy cost."
)


def percentiles(durations_ns: Sequence[int]) -> dict[str, float]:
    """Nearest-rank empirical percentiles in microseconds, including ties."""
    if not durations_ns:
        raise ValueError("at least one observation is required")
    ordered = sorted(durations_ns)
    return {
        f"p{p}_us": ordered[(p * len(ordered) + 99) // 100 - 1] / 1_000
        for p in (50, 95)
    }


def _join(texts: tuple[str, ...]) -> str:
    return "|".join(texts)


class _Fixture:
    def __init__(self, count: int) -> None:
        self.names = tuple(f"doc{i}" for i in range(count))
        readers = Readers.of("editor", "organizer")
        self.audience = Readers.of("organizer")
        self.sources = {
            name: Document(f"value-{index:04}", "v1", readers)
            for index, name in enumerate(self.names)
        }
        self.message = _join(tuple(doc.text for doc in self.sources.values()))
        routes = {"staff": Route(self.audience)}
        self.runtime = Runtime(self.sources, routes, {"compose": self._compose})
        self.spec = JobSpec("job", self.names[0], self.names, "compose", "staff", "job")
        self.plan = Plan(jobs=(self.spec,))

        self.directory = Directory(self.sources, routes, "v1")
        graph = Graph()
        parents = tuple(Edge(Kind.DATA, self.directory.at_read(graph, n)) for n in self.names)
        self.node = graph.derive("message", parents)
        evidence = self.node.evidence
        self.snapshot = Snapshot(
            evidence, self.audience, dict.fromkeys(evidence.roots, readers), True, True, "v1"
        )

    async def _compose(self, job: Job) -> None:
        values = tuple(job.input(name) for name in self.names)
        await job.dispatch(job.generate(_join, *values))

    async def _plain(self, log: list[tuple[str, Readers, str]]) -> None:
        async with asyncio.timeout(self.spec.timeout):
            texts = tuple(self.sources[name].text for name in self.names)
            log.append((self.spec.route, self.audience, _join(texts)))

    async def measure(self, phase: str) -> int:
        """Time exactly one call, then verify its result outside the interval."""
        if phase == "decide":
            start = perf_counter_ns()
            decision = decide(self.snapshot)
            elapsed = perf_counter_ns() - start
            valid = decision.verdict is Verdict.ALLOW
        elif phase == "snapshot_and_decide":
            start = perf_counter_ns()
            decision = self.directory.check(self.node, "staff")
            elapsed = perf_counter_ns() - start
            valid = decision.verdict is Verdict.ALLOW
        elif phase == "plain_python":
            start = perf_counter_ns()
            log: list[tuple[str, Readers, str]] = []
            await asyncio.gather(self._plain(log), return_exceptions=True)
            elapsed = perf_counter_ns() - start
            valid = log == [("staff", self.audience, self.message)]
        elif phase == "runtime":
            start = perf_counter_ns()
            result = await self.runtime.run(self.plan)
            elapsed = perf_counter_ns() - start
            valid = (
                result.ok
                and len(result.deliveries) == 1
                and result.deliveries[0].route == "staff"
                and result.deliveries[0].audience == self.audience
                and result.deliveries[0].text == self.message
                and result.graph.get(result.events[-1].node_id).evidence == self.node.evidence
            )
        else:
            raise ValueError(f"unknown phase {phase}")
        if not valid:
            raise RuntimeError(f"unexpected benchmark outcome in {phase}")
        return elapsed


async def benchmark(samples: int, warmup: int) -> list[dict[str, int | float | str]]:
    """Rotate the first phase each round and discard all warm-up observations."""
    if type(samples) is not int or samples < 1:
        raise ValueError("samples must be a positive integer")
    if type(warmup) is not int or warmup < 0:
        raise ValueError("warmup must be a nonnegative integer")
    phases = tuple(SCOPES)
    rows: list[dict[str, int | float | str]] = []
    for count in ROOT_COUNTS:
        fixture = _Fixture(count)
        timings: dict[str, list[int]] = {phase: [] for phase in phases}
        for index in range(-warmup, samples):
            offset = index % len(phases)
            for phase in phases[offset:] + phases[:offset]:
                elapsed = await fixture.measure(phase)
                if index >= 0:
                    timings[phase].append(elapsed)
        for phase in phases:
            rows.append({"roots": count, "phase": phase, **percentiles(timings[phase])})
    return rows


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=500, help="timed calls per phase and size")
    parser.add_argument("--warmup", type=int, default=50, help="discarded calls per phase and size")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.samples < 1 or args.warmup < 0:
        parser.error("--samples must be positive and --warmup must be nonnegative")
    rows = asyncio.run(benchmark(args.samples, args.warmup))
    if args.json:
        report = {
            "python": ".".join(map(str, sys.version_info[:3])),
            "platform": sys.platform,
            "samples": args.samples,
            "warmup": args.warmup,
            "clock": "perf_counter_ns",
            "method": "Nearest rank. One ALLOW call per observation. Rotating phase order.",
            "scopes": SCOPES,
            "comparison": COMPARISON,
            "rows": rows,
        }
        print(json.dumps(report, indent=2))
    else:
        print(f"Local ALLOW, nearest rank, samples={args.samples}, warmup={args.warmup}")
        print("roots  phase                      p50_us       p95_us")
        for row in rows:
            print(
                f"{row['roots']:>5}  {row['phase']:<22} "
                f"{row['p50_us']:>11.3f}  {row['p95_us']:>11.3f}"
            )
        for phase, scope in SCOPES.items():
            print(f"{phase} - {scope}")
        print(COMPARISON)


if __name__ == "__main__":
    main()
