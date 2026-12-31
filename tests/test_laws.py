"""Exhaustive checks over finite models, including a symbolic public audience."""

from __future__ import annotations

import unittest
from dataclasses import replace
from itertools import combinations, product

from agent_ifc.core import Evidence, Readers, Snapshot, SourceRef, Verdict, decide


def labels(*ids: str) -> tuple[Readers, ...]:
    finite = tuple(
        Readers.of(*subset)
        for size in range(len(ids) + 1)
        for subset in combinations(ids, size)
    )
    return (*finite, Readers.all())


class LatticeLaws(unittest.TestCase):
    def test_confidentiality_lattice(self) -> None:
        universe = labels("a", "b", "c")
        for a in universe:
            self.assertEqual(a.intersect(a), a)
            self.assertEqual(a.intersect(Readers.all()), a)
            self.assertTrue(a.intersect(Readers.of()).is_empty)
        for a, b in product(universe, repeat=2):
            self.assertEqual(a.intersect(b), b.intersect(a))
            self.assertEqual(a.intersect(b) == a, a.is_subset_of(b))
            self.assertEqual(a.is_subset_of(b) and b.is_subset_of(a), a == b)
        for a, b, c in product(universe, repeat=3):
            self.assertEqual(a.intersect(b).intersect(c), a.intersect(b.intersect(c)))
            self.assertEqual(
                c.is_subset_of(a.intersect(b)),
                c.is_subset_of(a) and c.is_subset_of(b),
            )

    def test_provenance_join(self) -> None:
        a = SourceRef("a", "v1", Readers.all())
        b = SourceRef("b", "v1", Readers.of("alice"))
        domain = {
            Evidence(frozenset(roots), complete)
            for roots in ((), (a,), (b,), (a, b))
            for complete in (False, True)
        }
        for left, right, third in product(domain, repeat=3):
            self.assertEqual(left.join(left), left)
            self.assertEqual(left.join(right), right.join(left))
            self.assertEqual(left.join(right).join(third), left.join(right.join(third)))
            self.assertEqual(left.join(right).roots, left.roots | right.roots)
            self.assertEqual(left.join(right).complete, left.complete and right.complete)

    def test_versioned_policy_against_plain_set_oracle(self) -> None:
        # The extra observer distinguishes a public channel from a channel
        # enumerating every known principal in this small example.
        ids = ("a", "b")
        public = frozenset((*ids, "anonymous"))
        domain = labels(*ids)

        def concrete(readers: Readers) -> frozenset[str]:
            return public if readers.is_all else readers.members

        for first, second, now_first, now_second, audience in product(domain, repeat=5):
            left = SourceRef("first", "v1", first)
            right = SourceRef("second", "v1", second)
            one = Snapshot(
                Evidence(frozenset({left})),
                audience,
                {left: now_first, right: now_second},
                True,
                True,
                "v1",
            )
            both = replace(one, evidence=one.evidence.join(Evidence(frozenset({right}))))
            allowed = concrete(first) & concrete(second) & concrete(now_first) & concrete(now_second)
            target = concrete(audience)
            if not target:
                expected = Verdict.UNKNOWN
            elif target <= allowed:
                expected = Verdict.ALLOW
            else:
                expected = Verdict.DENY
            result = decide(both)
            self.assertEqual(result.verdict, expected)
            if decide(one).verdict is Verdict.DENY:
                self.assertEqual(result.verdict, Verdict.DENY)

    def test_widening_a_denied_audience_never_authorizes(self) -> None:
        domain = labels("a", "b")
        for at_read, current, small, large in product(domain, repeat=4):
            if not small.is_subset_of(large):
                continue
            root = SourceRef("data", "v1", at_read)
            state = Snapshot(
                Evidence(frozenset({root})), small, {root: current}, True, True, "v1"
            )
            if decide(state).verdict is Verdict.DENY:
                self.assertEqual(decide(replace(state, audience=large)).verdict, Verdict.DENY)
