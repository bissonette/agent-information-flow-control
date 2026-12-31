"""Check benchmark design and output without imposing timing thresholds."""

from __future__ import annotations

import asyncio
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from agent_ifc import Decision, Verdict
from benchmarks import latency


class LatencyTests(unittest.TestCase):
    def test_nearest_rank_on_unsorted_observations(self) -> None:
        descending = list(range(20_000, 0, -1_000))
        self.assertEqual(latency.percentiles(descending), {"p50_us": 10.0, "p95_us": 19.0})
        self.assertEqual(latency.percentiles([650]), {"p50_us": 0.65, "p95_us": 0.65})
        with self.assertRaises(ValueError):
            latency.percentiles([])

    def test_warmup_is_discarded_and_phases_rotate(self) -> None:
        calls: list[str] = []

        async def sample(fixture: latency._Fixture, phase: str) -> int:
            calls.append(phase)
            return 500_000 if len(calls) <= len(latency.SCOPES) else 2_000

        with (
            patch.object(latency, "ROOT_COUNTS", (1,)),
            patch.object(latency._Fixture, "measure", sample),
        ):
            rows = asyncio.run(latency.benchmark(samples=2, warmup=1))
        phases = list(latency.SCOPES)
        self.assertEqual(calls, phases[-1:] + phases[:-1] + phases + phases[1:] + phases[:1])
        for row in rows:
            self.assertEqual(row["p50_us"], 2.0)
            self.assertEqual(row["p95_us"], 2.0)

    def test_real_calls_cover_each_size_and_phase(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            latency.main(["--samples", "2", "--warmup", "0", "--json"])
        report = json.loads(output.getvalue())
        self.assertEqual(report["samples"], 2)
        self.assertEqual(report["warmup"], 0)
        self.assertEqual(report["clock"], "perf_counter_ns")
        self.assertEqual(report["scopes"], latency.SCOPES)
        self.assertEqual(
            [(row["roots"], row["phase"]) for row in report["rows"]],
            [(n, phase) for n in latency.ROOT_COUNTS for phase in latency.SCOPES],
        )
        for row in report["rows"]:
            self.assertGreaterEqual(row["p50_us"], 0)
            self.assertGreaterEqual(row["p95_us"], row["p50_us"])

    def test_a_failed_decision_cannot_appear_as_a_fast_allow(self) -> None:
        denied = Decision(Verdict.DENY, ("UNAUTHORIZED",), "v1")
        with (
            patch.object(latency, "decide", return_value=denied),
            self.assertRaisesRegex(RuntimeError, "decide"),
        ):
            asyncio.run(latency.benchmark(samples=1, warmup=0))

    def test_invalid_sample_counts_fail_before_running(self) -> None:
        for samples, warmup in ((0, 0), (1, -1), (-1, 0), (True, 1), (2, False)):
            with self.subTest(samples=samples, warmup=warmup), self.assertRaises(ValueError):
                asyncio.run(latency.benchmark(samples, warmup))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            latency.main(["--samples", "0"])
        self.assertEqual(caught.exception.code, 2)
