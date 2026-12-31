"""Policy contracts for versioned reads, immutability and missing evidence."""

from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError, replace
from typing import Any

from agent_ifc.core import Decision, Evidence, Readers, Snapshot, SourceRef, Verdict, decide

PUBLIC = Readers.all()
ALICE = Readers.of("alice")
TEAM = Readers.of("alice", "bob")
ROSTER = SourceRef("roster", "v1", TEAM)
BASE = Snapshot(Evidence(frozenset({ROSTER})), ALICE, {ROSTER: TEAM}, True, True, "p1")


class PolicyTests(unittest.TestCase):
    def test_exact_case_sensitive_ids_and_symbolic_public(self) -> None:
        self.assertEqual(Readers.of("alice", "alice"), ALICE)
        self.assertFalse(Readers.of("Alice").is_subset_of(TEAM))
        self.assertFalse(PUBLIC.is_subset_of(Readers.of("*", "ALL")))
        self.assertFalse(PUBLIC.is_empty)
        self.assertTrue(Readers.of().is_empty)
        self.assertTrue(Readers.of().is_subset_of(ALICE))
        self.assertFalse(ALICE.is_subset_of(Readers.of()))

    def test_allow_requires_entire_audience(self) -> None:
        self.assertEqual(decide(BASE), Decision(Verdict.ALLOW, (), "p1"))
        self.assertEqual(decide(replace(BASE, audience=TEAM)).verdict, Verdict.ALLOW)
        for audience in (Readers.of("alice", "outsider"), PUBLIC):
            result = decide(replace(BASE, audience=audience))
            self.assertEqual(result.verdict, Verdict.DENY)
            self.assertEqual(result.reasons, ("AUDIENCE_TOO_BROAD",))

    def test_only_explicit_public_sources_can_reach_public(self) -> None:
        release = SourceRef("schedule", "v1", PUBLIC)
        snapshot = replace(
            BASE, audience=PUBLIC, evidence=Evidence(frozenset({release})), current={release: PUBLIC}
        )
        self.assertEqual(decide(snapshot).verdict, Verdict.ALLOW)
        self.assertEqual(decide(replace(snapshot, current={})).verdict, Verdict.UNKNOWN)

    def test_restrictions_at_both_points_in_time(self) -> None:
        revoked = replace(BASE, audience=TEAM, current={ROSTER: ALICE})
        expanded = replace(BASE, audience=PUBLIC, current={ROSTER: PUBLIC})
        for snapshot in (revoked, expanded, replace(BASE, current={ROSTER: Readers.of()})):
            self.assertEqual(decide(snapshot).verdict, Verdict.DENY)

    def test_only_the_exact_source_snapshot_counts(self) -> None:
        for other in (
            replace(ROSTER, source_id="other"),
            replace(ROSTER, version="v2"),
            replace(ROSTER, at_read=ALICE),
        ):
            result = decide(replace(BASE, current={other: PUBLIC}))
            self.assertEqual(result.verdict, Verdict.UNKNOWN)
            self.assertEqual(result.reasons, ("MISSING_CURRENT_RIGHTS",))

    def test_repeated_reads_do_not_collapse_different_restrictions(self) -> None:
        second = replace(ROSTER, at_read=ALICE)
        roots = BASE.evidence.join(Evidence(frozenset({second})))
        self.assertEqual(len(roots.roots), 2)
        snapshot = replace(BASE, evidence=roots, current={ROSTER: TEAM, second: TEAM})
        self.assertEqual(decide(snapshot).verdict, Verdict.ALLOW)
        self.assertEqual(decide(replace(snapshot, audience=TEAM)).verdict, Verdict.DENY)

    def test_empty_or_incomplete_provenance_survives_join(self) -> None:
        gap = Evidence(frozenset())
        self.assertFalse(gap.complete)
        for evidence in (
            gap,
            gap.join(BASE.evidence),
            BASE.evidence.join(gap),
            Evidence(BASE.evidence.roots, complete=False),
        ):
            result = decide(replace(BASE, evidence=evidence))
            self.assertEqual(result.verdict, Verdict.UNKNOWN)
            self.assertEqual(result.reasons, ("INCOMPLETE_PROVENANCE",))

    def test_missing_inputs_have_distinct_reasons(self) -> None:
        missing = replace(ROSTER, at_read=None)
        cases = (
            (replace(BASE, audience=Readers.of()), "EMPTY_AUDIENCE"),
            (replace(BASE, audience=None), "UNKNOWN_AUDIENCE"),
            (replace(BASE, authorized=None), "UNKNOWN_AUTHORIZATION"),
            (replace(BASE, in_scope=None), "UNKNOWN_SCOPE"),
            (replace(BASE, current={ROSTER: None}), "MISSING_CURRENT_RIGHTS"),
            (
                replace(BASE, evidence=Evidence(frozenset({missing})), current={missing: TEAM}),
                "MISSING_READ_RIGHTS",
            ),
        )
        for snapshot, code in cases:
            with self.subTest(code=code):
                self.assertEqual(decide(snapshot), Decision(Verdict.UNKNOWN, (code,), "p1"))

    def test_known_denial_precedes_uncertainty(self) -> None:
        missing = replace(ROSTER, at_read=None)
        uncertain = replace(BASE, audience=None, current={}, in_scope=None, authorized=None)
        for snapshot, reason in (
            (replace(uncertain, authorized=False), "UNAUTHORIZED"),
            (replace(uncertain, in_scope=False), "OUT_OF_SCOPE"),
            (replace(uncertain, audience=PUBLIC), "AUDIENCE_TOO_BROAD"),
            (
                replace(
                    uncertain,
                    audience=PUBLIC,
                    evidence=Evidence(frozenset({missing})),
                    current={missing: ALICE},
                ),
                "AUDIENCE_TOO_BROAD",
            ),
        ):
            result = decide(snapshot)
            self.assertEqual(result.verdict, Verdict.DENY)
            self.assertEqual(result.reasons[0], reason)
            self.assertGreater(len(result.reasons), 1)

    def test_reason_codes_are_stable_and_exclude_input_data(self) -> None:
        root = SourceRef("private-note", "v1", Readers.of("customer-123"))
        snapshot = replace(
            BASE,
            authorized=False,
            in_scope=False,
            evidence=BASE.evidence.join(Evidence(frozenset({root}))),
            current={},
            audience=PUBLIC,
            policy_version="p2",
        )
        result = decide(snapshot)
        self.assertEqual(
            result.reasons,
            ("AUDIENCE_TOO_BROAD", "OUT_OF_SCOPE", "UNAUTHORIZED", "MISSING_CURRENT_RIGHTS"),
        )
        self.assertEqual(result.policy_version, "p2")
        self.assertNotIn(root.source_id, repr(result))
        self.assertNotIn("customer-123", repr(result))

    def test_snapshot_is_immutable_after_construction(self) -> None:
        current = {ROSTER: ALICE}
        snapshot = replace(BASE, audience=TEAM, current=current)
        current[ROSTER] = TEAM
        self.assertEqual(decide(snapshot).verdict, Verdict.DENY)
        rights: Any = snapshot.current
        with self.assertRaises(TypeError):
            rights[ROSTER] = TEAM
        for obj, attr in (
            (snapshot, "authorized"),
            (snapshot.evidence, "complete"),
            (ROSTER, "at_read"),
            (ALICE, "members"),
            (decide(snapshot), "verdict"),
        ):
            with self.assertRaises(FrozenInstanceError):
                setattr(obj, attr, None)

    def test_reject_ambiguous_or_malformed_inputs(self) -> None:
        for text in ("", " ", " alice", "bob\n"):
            with self.assertRaises(ValueError):
                Readers.of(text)
            with self.assertRaises(ValueError):
                SourceRef(text, "v1", TEAM)
            with self.assertRaises(ValueError):
                SourceRef("roster", text, TEAM)
            with self.assertRaises(ValueError):
                replace(BASE, policy_version=text)
        with self.assertRaises(ValueError):
            Readers(frozenset({"alice"}), is_all=True)

        invalid: Any = 1
        for factory in (
            lambda: Readers(invalid),
            lambda: Readers.of(invalid),
            lambda: Readers(frozenset(), is_all=invalid),
            lambda: Evidence(invalid),
            lambda: Evidence(frozenset({invalid})),
            lambda: Evidence(BASE.evidence.roots, complete=invalid),
            lambda: SourceRef("x", "v1", invalid),
            lambda: replace(BASE, evidence=invalid),
            lambda: replace(BASE, authorized=invalid),
            lambda: replace(BASE, in_scope=invalid),
            lambda: replace(BASE, current=invalid),
            lambda: replace(BASE, current={ROSTER: invalid}),
            lambda: replace(BASE, current={invalid: TEAM}),
            lambda: replace(BASE, audience=invalid),
            lambda: Decision(invalid, (), "p1"),
            lambda: Decision(Verdict.DENY, invalid, "p1"),
            lambda: decide(invalid),
        ):
            with self.assertRaises(TypeError):
                factory()
