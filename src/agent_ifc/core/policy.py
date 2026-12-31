"""Deterministic decisions over an immutable snapshot. No I/O occurs here."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from .labels import Evidence, Readers, SourceRef, _identifier


class Verdict(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Rights, scope and exact audience resolved for one prospective action."""

    evidence: Evidence
    audience: Readers | None
    current: Mapping[SourceRef, Readers | None]
    authorized: bool | None
    in_scope: bool | None
    policy_version: str

    def __post_init__(self) -> None:
        _identifier(self.policy_version, "policy_version")
        if not isinstance(self.evidence, Evidence):
            raise TypeError("evidence must be Evidence")
        if self.audience is not None and not isinstance(self.audience, Readers):
            raise TypeError("audience must be Readers or None")
        for flag in (self.authorized, self.in_scope):
            if flag is not None and type(flag) is not bool:
                raise TypeError("authorization and scope must be booleans or None")
        if not isinstance(self.current, Mapping):
            raise TypeError("current must be a mapping")
        # Freeze a private copy. A proxy around the caller's mapping would
        # still change if the directory updated its own dictionary.
        rights = dict(self.current)
        for ref, readers in rights.items():
            if not isinstance(ref, SourceRef):
                raise TypeError("current keys must be SourceRef")
            if readers is not None and not isinstance(readers, Readers):
                raise TypeError("current values must be Readers or None")
        object.__setattr__(self, "current", MappingProxyType(rights))


@dataclass(frozen=True, slots=True)
class Decision:
    """Diagnostic result for this snapshot only. Reasons exclude source data."""

    verdict: Verdict
    reasons: tuple[str, ...]
    policy_version: str

    def __post_init__(self) -> None:
        _identifier(self.policy_version, "policy_version")
        if not isinstance(self.verdict, Verdict):
            raise TypeError("verdict must be Verdict")
        if not isinstance(self.reasons, tuple):
            raise TypeError("reasons must be a tuple")
        for reason in self.reasons:
            _identifier(reason, "reason")


def decide(snapshot: Snapshot) -> Decision:
    """A known violation takes precedence over any missing evidence.

    Check read-time and current rights separately so an unavailable lookup
    cannot hide a known restriction. Only ALLOW permits a dispatch.
    """
    if not isinstance(snapshot, Snapshot):
        raise TypeError("snapshot must be Snapshot")
    violations: set[str] = set()
    gaps: set[str] = set()
    if snapshot.authorized is False:
        violations.add("UNAUTHORIZED")
    elif snapshot.authorized is None:
        gaps.add("UNKNOWN_AUTHORIZATION")
    if snapshot.in_scope is False:
        violations.add("OUT_OF_SCOPE")
    elif snapshot.in_scope is None:
        gaps.add("UNKNOWN_SCOPE")

    audience = snapshot.audience
    if audience is None:
        gaps.add("UNKNOWN_AUDIENCE")
    elif audience.is_empty:
        gaps.add("EMPTY_AUDIENCE")
    if not snapshot.evidence.complete:
        gaps.add("INCOMPLETE_PROVENANCE")

    for root in snapshot.evidence.roots:
        for rights, missing in (
            (root.at_read, "MISSING_READ_RIGHTS"),
            (snapshot.current.get(root), "MISSING_CURRENT_RIGHTS"),
        ):
            if rights is None:
                gaps.add(missing)
            elif audience is not None and not audience.is_subset_of(rights):
                violations.add("AUDIENCE_TOO_BROAD")

    # Sort within each category to make audit records independent of hash order.
    reasons = tuple(sorted(violations) + sorted(gaps))
    if violations:
        verdict = Verdict.DENY
    elif gaps:
        verdict = Verdict.UNKNOWN
    else:
        verdict = Verdict.ALLOW
    return Decision(verdict, reasons, snapshot.policy_version)
