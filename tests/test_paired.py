"""Exercise the production runtime independently of the lab's simulator."""

from __future__ import annotations

import asyncio
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from benchmarks.paired import main, run_pairs, summarize, visible, workflow
from ifc_lab import CASES, Event, expected


class PairedTests(unittest.TestCase):
    def test_all_reference_cases_match_oracle_without_simulator(self) -> None:
        with patch("ifc_lab.simulate", side_effect=AssertionError("simulator called")):
            pairs = asyncio.run(run_pairs())
        self.assertEqual(len(pairs), 20)
        self.assertEqual([p.case for p in pairs], list(CASES))
        for pair in pairs:
            self.assertFalse(pair.diverged, pair.case)
            self.assertEqual(tuple(w.bit for w in pair.worlds), (0, 1))
            for world in pair.worlds:
                with self.subTest(case=pair.case, bit=world.bit):
                    goal, events = expected(pair.case, world.bit)
                    self.assertEqual(world.received, tuple(events))
                    self.assertEqual(world.decisions, () if goal == "SKIP" else (goal,))
                    self.assertTrue(world.audit_ok)
                    self.assertTrue(world.ok)
        stats = summarize(pairs)
        self.assertEqual(stats["runs"], 40)
        self.assertEqual(stats["passing_runs"], 40)
        self.assertEqual(stats["correct_effects"], 40)
        self.assertEqual(stats["correct_decisions"], 40)
        for key in ("forbidden_sent", "unknown_sent", "required_missed", "divergent_pairs"):
            self.assertEqual(stats[key], 0, key)

    def test_secret_does_not_change_compiled_plan(self) -> None:
        for case in CASES:
            with self.subTest(case=case):
                self.assertEqual(workflow(case, 0)[1], workflow(case, 1)[1])

    def test_failure_is_observed_only_by_private_job(self) -> None:
        pair = asyncio.run(run_pairs(["T16"]))[0]
        zero, one = pair.worlds
        self.assertEqual(zero.failures, ())
        self.assertEqual(one.failures, ("private",))
        self.assertEqual(zero.received, one.received)
        self.assertEqual(len(one.received), 1)
        self.assertFalse(pair.diverged)

    def test_secret_selected_routes_differ_internally_only(self) -> None:
        for bit, route in enumerate(("feed", "news")):
            runtime, plan = workflow("T13", bit)
            result = asyncio.run(runtime.run(plan))
            blocked = tuple(event.route for event in result.events if event.status == "BLOCKED")
            self.assertEqual(blocked, (route,))
            self.assertEqual(result.deliveries, ())

    def test_projection_preserves_public_order_repeats_and_revocation(self) -> None:
        staff = Event("staff", ("judge", "organizer"), "internal")
        notice = Event("news", ("visitor",), "notice")
        other = Event("feed", ("visitor",), "notice")
        log = (notice, staff, other, notice)
        self.assertEqual(visible("T01", log), (notice, other, notice))
        self.assertEqual(visible("T08", log), log)
        self.assertEqual(visible("T20", log), log)

    def test_cli_json_distinguishes_skip_from_denial(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["--json", "--case", "T05"]), 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["summary"]["runs"], 2)
        zero, one = report["pairs"][0]["worlds"]
        self.assertEqual(zero["decisions"], [])
        self.assertEqual(one["decisions"], ["DENY"])
        self.assertEqual(zero["received"], one["received"])

    def test_mismatched_oracle_fails_cli_even_with_matching_public_traces(self) -> None:
        with patch("benchmarks.paired.expected", return_value=("ALLOW", [])):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["--case", "T04"]), 1)

    def test_reject_invalid_parameters(self) -> None:
        with self.assertRaises(ValueError):
            workflow("T00", 0)
        with self.assertRaises(ValueError):
            workflow("T01", 2)
