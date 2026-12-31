"""Check the shared fixtures independently of the optional FIDES installation."""

import unittest
from collections import Counter

from agent_ifc import Verdict
from benchmarks.fides import agent_ifc, cases


class ProjectionTests(unittest.TestCase):
    def test_domain_and_decisions(self):
        rows = list(cases())
        self.assertEqual(len({(src, dest) for src, dest, _ in rows}), 775)
        # Each of the five destinations accepts 1, 2, 3, 3 or 5 input classes.
        allowed = sum(n**k for n in (1, 2, 3, 3, 5) for k in (1, 2, 3))
        self.assertEqual(Counter(ok for _, _, ok in rows), {True: allowed, False: 775 - allowed})
        for inputs, route, ok in rows:
            expected = Verdict.ALLOW if ok else Verdict.DENY
            self.assertEqual(agent_ifc(inputs, route), expected, (inputs, route))

    def test_two_subjects_need_a_jointly_authorized_destination(self):
        self.assertEqual(agent_ifc(("a", "b"), "ab"), Verdict.ALLOW)
        self.assertEqual(agent_ifc(("a", "b"), "a"), Verdict.DENY)
        self.assertEqual(agent_ifc(("a",), "b"), Verdict.DENY)
