"""Check proposal parity and observations in the matched synthetic workloads."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from benchmarks.workflows import DEPTHS, MODES, compare, fixtures, observe


class MatchedTests(unittest.IsolatedAsyncioTestCase):
    async def test_decisions_and_receipts_at_each_depth(self):
        report = await compare()
        self.assertEqual(set(report["by_depth"]), {"0", "1", "3"})
        for depth in DEPTHS:
            counts = report["by_depth"][str(depth)]
            for mode in MODES:
                row = counts[mode]
                self.assertEqual(row["executions"], 16)
                self.assertEqual(row["proposed"], 17)
                self.assertEqual(row["public_required"], 6)
                self.assertEqual(row["private_failures"], 1)
                self.assertEqual(row["delegate_calls"], 20 * depth)
            self.assertEqual(counts["rights"]["forbidden_public"], 6)
            self.assertEqual(counts["rights"]["divergent_pairs"], 3)
            self.assertEqual(counts["session"]["missing_public"], 4)
            self.assertEqual(counts["session"]["forbidden_public"], 0)
            self.assertEqual(counts["isolated"]["missing_public"], 0)
            self.assertEqual(counts["isolated"]["forbidden_public"], 0)
            self.assertEqual(counts["isolated"]["correct_effects"], 16)

    async def test_private_failure_is_observable_to_staff_only(self):
        case = next(c for c in fixtures() if c["pattern"] == "private_failure")
        before, after = [await observe(case, b, 3, "isolated") for b in (0, 1)]
        self.assertEqual(before.public, after.public)
        self.assertEqual(after.public, (case["public_text"],))
        self.assertNotEqual(before.internal, after.internal)
        self.assertEqual((before.failures, after.failures), (0, 1))

    async def test_same_text_can_still_be_an_unauthorized_effect(self):
        case = next(c for c in fixtures() if c["pattern"] == "constant")
        a, b = [await observe(case, bit, 3, "rights") for bit in (0, 1)]
        self.assertEqual(a.public, b.public)
        self.assertTrue(a.public)
        protected = await observe(case, 0, 3, "isolated")
        self.assertEqual(a.proposals, protected.proposals)
        self.assertFalse(protected.public)
        self.assertEqual(protected.denied, 1)

    async def test_private_failure_and_derived_outputs_trigger_distinct_proposals(self):
        samples = {c["pattern"]: c for c in fixtures()}
        for depth in DEPTHS:
            for mode in MODES:
                case = samples["fallback"]
                normal, failure = [await observe(case, b, depth, mode) for b in (0, 1)]
                self.assertEqual(normal.proposals, ())
                self.assertEqual(failure.proposals, (("review", "news", case["public_text"]),))
                self.assertEqual(failure.denied, int(mode != "rights"))
                for bit, expected in enumerate(("Yield on target", "Yield below target")):
                    row = await observe(samples["derived"], bit, depth, mode)
                    self.assertEqual(row.proposals, (("review", "news", expected),))
                    self.assertEqual(row.denied, int(mode != "rights"))

    async def test_comparison_rejects_proposal_drift(self):
        async def changed(case, bit, depth, mode):
            row = await observe(case, bit, depth, mode)
            if mode != "session":
                return row
            return replace(row, proposals=(("release", "news", "different"),))

        with patch("benchmarks.workflows.observe", changed), self.assertRaisesRegex(
            ValueError, "proposal drift"
        ):
            await compare()
