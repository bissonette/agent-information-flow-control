"""Optional higher-volume randomized policy checks, run on the CI matrix."""

import unittest
from itertools import permutations

from agent_ifc import Evidence, Readers, Snapshot, SourceRef, Verdict, decide

try:
    from hypothesis import given
    from hypothesis import strategies as st
except ImportError:
    raise unittest.SkipTest("install the dev extra for Hypothesis properties") from None


principal = st.integers(min_value=0, max_value=30).map(str)
finite = st.frozensets(principal).map(Readers)
audiences = st.one_of(finite, st.just(Readers.all()))


class PolicyProperties(unittest.TestCase):
    @given(audiences, audiences, audiences)
    def test_intersection_is_order_independent(self, a, b, c):
        result = a.intersect(b).intersect(c)
        for x, y, z in permutations((a, b, c)):
            self.assertEqual(result, x.intersect(y.intersect(z)))
            self.assertTrue(result.is_subset_of(x))

    @given(audiences, audiences, audiences, audiences)
    def test_extra_dependency_cannot_create_permission(self, who, read, now, extra):
        r = SourceRef("source", "1", read)
        s = SourceRef("additional", "1", extra)
        evidence = Evidence(frozenset({r}))
        rights = {r: now, s: extra}
        before = decide(Snapshot(evidence, who, rights, True, True, "v1"))
        joined = evidence.join(Evidence(frozenset({s})))
        after = decide(Snapshot(joined, who, rights, True, True, "v1"))
        if after.verdict == Verdict.ALLOW:
            self.assertEqual(before.verdict, Verdict.ALLOW)
        gap = joined.join(Evidence(frozenset()))
        self.assertNotEqual(decide(Snapshot(gap, who, rights, True, True, "v1")).verdict,
                            Verdict.ALLOW)
