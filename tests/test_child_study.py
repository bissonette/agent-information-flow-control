"""Check that the offline comparison changes only the intended graph edges."""

import json
import unittest
from dataclasses import replace

from benchmarks.child.annotations import load_labels
from benchmarks.child.runner import run
from benchmarks.child.study import HERE, Trial, study, summarize, verify


class ChildStudyTests(unittest.IsolatedAsyncioTestCase):
    async def test_complete_study_and_denominators(self):
        report = await study()
        published = HERE.parent / "results" / "child.json"
        self.assertEqual(report, json.loads(published.read_text(encoding="utf-8"))["report"])
        self.assertEqual(len(report["trials"]), 72)
        self.assertEqual(report["by_depth"]["1"], report["by_depth"]["3"])
        full = report["totals"]["actual"]
        offline = report["totals"]["without_return"]
        self.assertEqual(full["business"], {
            "REQUIRED": 32, "FORBIDDEN": 18, "HOLD": 6, "NONE": 16,
        })
        self.assertEqual(full["decisions"], {"ALLOW": 28, "DENY": 22, "UNKNOWN": 6, "SKIP": 16})
        self.assertEqual(full["required_missed"], 4)
        self.assertEqual(full["forbidden_sent"], 0)
        self.assertEqual(full["unverified_sent"], 0)
        self.assertEqual(full["divergence_by_obligation"], {
            "REQUIRED": 8, "FORBIDDEN": 0, "HOLD": 0,
        })
        self.assertEqual(offline["divergence_by_obligation"], {
            "REQUIRED": 8, "FORBIDDEN": 10, "HOLD": 2,
        })
        self.assertEqual(offline["pairs_by_obligation"], {
            "REQUIRED": 18, "FORBIDDEN": 14, "HOLD": 4,
        })

    async def test_child_return_and_explicit_data_survive_different_paths(self):
        cases = {c["id"]: c for c in json.loads((HERE / "cases.json").read_text())}
        labels = load_labels(HERE / "reference.json")
        for key, actual, alternate in (
            ("C01", "ALLOW", "ALLOW"), ("C02", "DENY", "ALLOW"),
            ("C03", "DENY", "ALLOW"), ("C04", "DENY", "DENY"),
            ("C05", "DENY", "ALLOW"), ("C06", "ALLOW", "ALLOW"),
            ("C10", "DENY", "DENY"), ("C12", "UNKNOWN", "UNKNOWN"),
            ("C14", "UNKNOWN", "ALLOW"),
        ):
            trace = await run(cases[key], 1, 3)
            original = trace.result.deliveries
            trial = verify(cases[key], 3, 1, trace, labels[key])
            self.assertEqual((trial.actual, trial.without_return), (actual, alternate), key)
            self.assertIs(trace.result.deliveries, original)
            self.assertEqual(len(original), 1 + (actual == "ALLOW"))

    async def test_missing_clock_and_changed_proposal_are_rejected(self):
        case = json.loads((HERE / "cases.json").read_text())[0]
        labels = load_labels(HERE / "reference.json")[case["id"]]
        trace = await run(case, 1, 1)
        wrong = replace(trace.result, deliveries=tuple(
            replace(d, text="wrong") if d.operation_id == "clock" else d
            for d in trace.result.deliveries
        ))
        with self.assertRaisesRegex(ValueError, "independent delivery"):
            verify(case, 1, 1, replace(trace, result=wrong), labels)
        with self.assertRaisesRegex(ValueError, "proposal shape"):
            verify(case, 1, 1, replace(trace, proposal=None), labels)
        with self.assertRaisesRegex(ValueError, "policy expected"):
            verify(case, 1, 1, trace, {**labels, "policy": ["ALLOW", "DENY"]})

    def test_incomplete_or_duplicate_pair_never_counts_as_success(self):
        row = Trial("C00", 1, 0, "REQUIRED", "ALLOW", "ALLOW", "fixed")
        with self.assertRaisesRegex(ValueError, "incomplete pair"):
            summarize([row], offline=False)
        with self.assertRaisesRegex(ValueError, "duplicate world"):
            summarize([row, row], offline=False)
