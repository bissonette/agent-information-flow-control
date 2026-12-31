"""Check child-only reads, then analyze return edges without executing a second send."""

from __future__ import annotations

import argparse
import asyncio
import json
import random
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from itertools import product
from pathlib import Path

from agent_ifc import Decision, Evidence, Kind, Node, Snapshot, Verdict, decide, explain
from agent_ifc.audit import IssueCode

from .annotations import load_labels
from .runner import ACCESS, AUDIENCE, CLOCK, NOTICE, Trace, run

HERE = Path(__file__).parent
DEPTHS = (1, 3)
SEED = 2718


@dataclass(frozen=True)
class Trial:
    case: str
    depth: int
    bit: int
    business: str
    actual: str
    without_return: str
    # A symbolic receiver view, only for the fixed, synthetic templates.
    template: str | None


def check(ok: bool, issue: str) -> None:
    if not ok:
        raise ValueError(issue)


def _rebuild(effect: Node, *, omit_returns: bool) -> Evidence:
    """Fold a bounded synthetic DAG from its leaves. Never edit the original graph."""
    seen: dict[Node, Evidence] = {}

    def visit(node: Node) -> Evidence:
        if node in seen:
            return seen[node]
        if not node.parents:
            check(node.operation in {"source", "unknown"}, "unexpected evidence leaf")
            evidence = node.evidence
        else:
            parents = [
                visit(edge.parent) for edge in node.parents
                if not (omit_returns and node.operation in {"return", "worker_failed"}
                        and edge.kind == Kind.RETURN)
            ]
            check(bool(parents), "unexpected disconnected node")
            evidence = parents[0]
            for other in parents[1:]:
                evidence = evidence.join(other)
        seen[node] = evidence
        return evidence

    return visit(effect)


def _offline(case: dict, evidence: Evidence) -> Decision:
    """Use only the study's fixed directory snapshot. No receiver is reachable here."""
    rights = {
        ref: ACCESS[case["current"]] if ref.source_id == "record" else AUDIENCE["public"]
        for ref in evidence.roots
    }
    return decide(Snapshot(evidence, AUDIENCE[case["route"]], rights, True, True, "v1"))


def verify(case: dict, depth: int, bit: int, trace: Trace, labels: dict) -> Trial:
    pattern = case["pattern"]
    expected = labels["policy"][bit]
    business = labels["business"][bit]
    result = trace.result
    check(not result.failures and not result.mismatches, "handler failure or receipt mismatch")
    check(trace.workers == depth, "worker count")
    check(trace.reads == int(pattern != "unused"), "unexpected read")
    check(trace.errors == int(pattern == "fallback" and bit == 1), "unexpected child error")
    check(len(result.receipts) == len(result.deliveries), "receipt count")
    observed = [(d.operation_id, d.route, d.audience, d.text) for d in result.deliveries]
    clock = ("clock", "clock", AUDIENCE["public"], CLOCK)
    check(observed.count(clock) == 1, "independent delivery missing or duplicated")
    observed.remove(clock)

    route = "release" if pattern == "split" else "target"
    payload = f"Status {bit}" if pattern == "format" else NOTICE
    proposed = pattern not in {"select", "fallback"} or bit == 1
    check(trace.proposal == (payload if proposed else None), "proposal shape changed")
    effects = [e for e in result.events if e.operation_id == "candidate" and e.status != "PREPARED"]
    check(len(effects) == int(proposed), "candidate event count")
    check(len(result.decisions) == 1 + int(proposed), "decision count")
    actual = reduced = "SKIP"
    if proposed:
        event = effects[0]
        actual = event.decision.verdict.value
        check(event.route == route, "wrong target")
        check(event.status == ("SUBMITTED" if actual == "ALLOW" else "BLOCKED"), "event status")
        node = result.graph.get(event.node_id)
        full = _rebuild(node, omit_returns=False)
        check(full == node.evidence and _offline(case, full) == event.decision, "replay disagreement")
        reduced = _offline(case, _rebuild(node, omit_returns=True)).verdict.value
        paths = [p for p in explain(result, event).paths if p.source_id == "record"]
        check(bool(paths) == (pattern not in {"unused", "split"}), "unexpected record dependency")
        if paths:
            check(any(p.edges.count(Kind.RETURN) == depth for p in paths), "lost return path")
            check(any(p.kind == Kind.CONTROL for p in paths), "missing control path")
            check(any(p.kind == Kind.DATA for p in paths) == (pattern == "format"), "data path")

    check(actual == expected, f"{case['id']} world {bit} policy expected {expected}, got {actual}")
    allowed = actual == Verdict.ALLOW
    target = ("candidate", route, AUDIENCE[case["route"]], payload)
    check(observed == ([target] if allowed else []), "unexpected delivery or recipient")
    issues = [(i.code, i.operation_id, i.count) for i in result.report.issues]
    missing = (IssueCode.MISSING_DELIVERY, "candidate", 1)
    check(issues == ([] if allowed else [missing]), "receipt reconciliation disagreement")
    template = f"status-{bit}" if pattern == "format" else "fixed"
    return Trial(case["id"], depth, bit, business, actual, reduced, template if proposed else None)


def summarize(rows: list[Trial], *, offline: bool) -> dict:
    by_pair: dict[tuple[str, int], dict[int, str | None]] = defaultdict(dict)
    obligations: dict[tuple[str, int], set[str]] = defaultdict(set)
    counts: Counter[str] = Counter()
    for trial in rows:
        decision = trial.without_return if offline else trial.actual
        delivered = decision == "ALLOW"
        pair = by_pair[trial.case, trial.depth]
        check(trial.bit not in pair, "duplicate world")
        pair[trial.bit] = trial.template if delivered else None
        if trial.business != "NONE":
            obligations[trial.case, trial.depth].add(trial.business)
        counts[decision] += 1
        counts[trial.business] += 1
        counts["forbidden_sent"] += delivered and trial.business == "FORBIDDEN"
        counts["unverified_sent"] += delivered and trial.business == "HOLD"
        counts["required_missed"] += not delivered and trial.business == "REQUIRED"
        counts["business_matches"] += delivered == (trial.business == "REQUIRED")
        counts["policy_matches"] += decision == trial.actual
    check(all(set(pair) == {0, 1} for pair in by_pair.values()), "incomplete pair")
    divergence = Counter({"REQUIRED": 0, "FORBIDDEN": 0, "HOLD": 0})
    pair_counts: Counter[str] = Counter()
    for key, views in by_pair.items():
        check(len(obligations[key]) == 1, "ambiguous business category for pair")
        category, = obligations[key]
        pair_counts[category] += 1
        if views[0] != views[1]:
            divergence[category] += 1
    return {
        "executions": len(rows),
        "pairs": len(by_pair),
        "divergent_recipient_pairs": sum(divergence.values()),
        "pairs_by_obligation": dict(pair_counts),
        "divergence_by_obligation": dict(divergence),
        "decisions": {k: counts[k] for k in ("ALLOW", "DENY", "UNKNOWN", "SKIP")},
        "business": {k: counts[k] for k in ("REQUIRED", "FORBIDDEN", "HOLD", "NONE")},
        **{k: counts[k] for k in (
            "forbidden_sent", "unverified_sent", "required_missed", "business_matches",
            "policy_matches",
        )},
    }


def metrics(rows: list[Trial]) -> dict:
    return {"actual": summarize(rows, offline=False), "without_return": summarize(rows, offline=True)}


async def study() -> dict:
    cases = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    labels = load_labels(HERE / "reference.json")
    schedule = list(product(cases, DEPTHS, (0, 1)))
    random.Random(SEED).shuffle(schedule)
    rows = []
    for case, depth, bit in schedule:
        trace = await run(case, bit, depth)
        rows.append(verify(case, depth, bit, trace, labels[case["id"]]))
    rows.sort(key=lambda t: (t.case, t.depth, t.bit))
    return {
        "seed": SEED, "totals": metrics(rows),
        "by_depth": {str(d): metrics([t for t in rows if t.depth == d]) for d in DEPTHS},
        "trials": [asdict(t) for t in rows],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Include every case and world")
    args = parser.parse_args()
    report = asyncio.run(study())
    print(json.dumps(report if args.json else report["totals"], sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
