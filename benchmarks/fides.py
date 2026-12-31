"""Exhaustive comparison on a finite shared confidentiality policy.

Run with agent-framework-core==1.29.0 installed. Only the comparison runner
needs the extra dependency. No model, tool invocation or network I/O is used.
"""

from __future__ import annotations

import json
from collections import Counter
from importlib.metadata import version
from itertools import product

from agent_ifc import Evidence, Readers, Snapshot, SourceRef, Verdict, decide

PIN = "1.29.0"
# A and B have the same local ID in different tenants. A destination can be
# approved to process both. Its own route ID is distinct from either subject.
SUBJECTS = {
    "a": {"tenant_id": "alpha", "user_id": "example"},
    "b": {"tenant_id": "beta", "user_id": "example"},
}
CLASSES = ("public", "private", "a", "b", "ab")
# Business oracle, expressed per destination as the kinds of data it accepts.
ACCEPTS = {
    "public": {"public"},
    "private": {"public", "private"},
    "a": {"public", "private", "a"},
    "b": {"public", "private", "b"},
    "ab": {"public", "private", "a", "b", "ab"},
}
# Agent IFC labels, expressed per source as sets of permitted route identities.
READERS = {
    "public": Readers.all(),
    "private": Readers.of("private", "a", "b", "ab"),
    "a": Readers.of("a", "ab"),
    "b": Readers.of("b", "ab"),
    "ab": Readers.of("ab"),
}


def cases():
    for length in (1, 2, 3):
        for inputs in product(CLASSES, repeat=length):
            for destination in CLASSES:
                yield inputs, destination, all(k in ACCEPTS[destination] for k in inputs)


def agent_ifc(inputs: tuple[str, ...], destination: str) -> Verdict:
    roots = frozenset(SourceRef(f"input-{i}", "1", READERS[k]) for i, k in enumerate(inputs))
    audience = Readers.all() if destination == "public" else Readers.of(destination)
    return decide(Snapshot(
        evidence=Evidence(roots), audience=audience,
        current={root: root.at_read for root in roots},
        authorized=True, in_scope=True, policy_version="finite-v1",
    )).verdict


def compare() -> dict:
    installed = version("agent-framework-core")
    if installed != PIN:
        raise RuntimeError(f"Expected agent-framework-core=={PIN}, found {installed}")
    from agent_framework.security import (
        PRINCIPAL_METADATA_KEY,
        ConfidentialityLabel,
        ContentLabel,
        check_confidentiality_allowed,
        combine_labels,
    )

    def level(kind):
        if kind == "public":
            return ConfidentialityLabel.PUBLIC
        if kind == "private":
            return ConfidentialityLabel.PRIVATE
        return ConfidentialityLabel.USER_IDENTITY

    def principals(kind):
        return [dict(SUBJECTS[p]) for p in kind] if kind in {"a", "b", "ab"} else None

    def label(kind):
        ids = principals(kind)
        metadata = {PRINCIPAL_METADATA_KEY: ids} if ids else {}
        return ContentLabel(confidentiality=level(kind), metadata=metadata)

    counts: Counter[str] = Counter()
    mismatches = []
    for inputs, destination, allowed in cases():
        expected = Verdict.ALLOW if allowed else Verdict.DENY
        local = agent_ifc(inputs, destination)
        joined = combine_labels(*(label(k) for k in inputs))
        external = check_confidentiality_allowed(
            joined, level(destination), authorized_principals=principals(destination)
        )
        counts[expected.value] += 1
        counts["agent_ifc_matches"] += local == expected
        counts["fides_matches"] += external is allowed
        if local != expected or external is not allowed:
            mismatches.append({
                "sources": inputs, "destination": destination, "expected": expected,
                "agent_ifc": local, "fides_allowed": external,
            })
    return {
        "agent-framework-core": installed, "policy": "finite-v1", "counts": dict(counts),
        "disagreements_with_oracle": len(mismatches), "first_mismatches": mismatches[:10],
    }


if __name__ == "__main__":
    report = compare()
    print("IFC_FIDES", json.dumps(report, sort_keys=True))
    if report["disagreements_with_oracle"]:
        raise SystemExit(1)
