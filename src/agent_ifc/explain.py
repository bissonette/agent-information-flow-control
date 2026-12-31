"""Restricted operator diagnostics for recorded events.

Use opaque application identifiers for jobs, sources, routes and versions.
Even without payloads, the dependency structure can reveal private decisions.
"""

from __future__ import annotations

from dataclasses import dataclass

from .core import SourceRef, Verdict
from .core.provenance import Kind, Node
from .gateway import Event
from .runtime import Result


@dataclass(frozen=True, slots=True)
class DependencyPath:
    """One witness from a source to a zero-based input of the effect.

    edges[i] connects operations[i] to operations[i + 1]. Multiple input
    positions can share a kind, for example two model arguments.
    """

    source_id: str
    version: str
    input_index: int
    operations: tuple[str, ...]
    edges: tuple[Kind, ...]

    @property
    def kind(self) -> Kind:
        return self.edges[-1]

    def to_dict(self) -> dict[str, object]:
        return {
            "source_id": self.source_id,
            "version": self.version,
            "input_index": self.input_index,
            "kind": self.kind.value,
            "operations": list(self.operations),
            "edges": [edge.value for edge in self.edges],
        }


@dataclass(frozen=True, slots=True)
class Explanation:
    """An event's recorded decision and dependency witnesses.

    Completeness describes provenance only. Reason codes apply to the whole
    event. The graph does not record per-source permissions at dispatch.
    """

    status: str
    operation_id: str
    operation: str
    route: str
    policy_version: str
    verdict: Verdict
    reasons: tuple[str, ...]
    complete: bool
    paths: tuple[DependencyPath, ...]

    def to_dict(self) -> dict[str, object]:
        """Return a fresh JSON-compatible projection without runtime identifiers."""
        return {
            "status": self.status,
            "operation_id": self.operation_id,
            "operation": self.operation,
            "route": self.route,
            "policy_version": self.policy_version,
            "verdict": self.verdict.value,
            "reasons": list(self.reasons),
            "complete": self.complete,
            "paths": [path.to_dict() for path in self.paths],
        }


def _witness(effect: Node, index: int, root: SourceRef) -> DependencyPath:
    edge = effect.parents[index]
    operations = [effect.operation]
    edges = [edge.kind]
    current = edge.parent
    while current.parents:
        operations.append(current.operation)
        # A caller's earlier context may already contain the source. Prefer
        # the worker return over this shortcut, then follow graph edge order.
        edge = max(
            (e for e in current.parents if root in e.parent.evidence.roots),
            key=lambda e: e.kind == Kind.RETURN,
        )
        edges.append(edge.kind)
        current = edge.parent
    operations.append(current.operation)
    return DependencyPath(
        root.source_id, root.version, index, tuple(reversed(operations)), tuple(reversed(edges))
    )


def _paths(effect: Node) -> tuple[DependencyPath, ...]:
    # Different read-time ACL snapshots can belong to one source version.
    # Resolve ties using only visible structural information, never ACL order.
    paths: dict[tuple[int, str, str], DependencyPath] = {}
    for index, edge in enumerate(effect.parents):
        for root in edge.parent.evidence.roots:
            path = _witness(effect, index, root)
            key = index, root.source_id, root.version
            previous = paths.get(key)
            if previous is None or _rank(path) < _rank(previous):
                paths[key] = path
    return tuple(paths[key] for key in sorted(paths))


def _rank(path: DependencyPath) -> tuple[int, tuple[str, ...], tuple[Kind, ...]]:
    return -path.edges.count(Kind.RETURN), path.operations, path.edges


def explain(result: Result, event: Event) -> Explanation:
    """Explain one original event from a trusted run without re-evaluating it."""
    if not isinstance(result, Result) or not isinstance(event, Event):
        raise TypeError("expected a Result and an Event")
    if not any(recorded is event for recorded in result.events):
        raise ValueError("event does not belong to this result")
    effect = result.graph.get(event.node_id)
    return Explanation(
        status=event.status,
        operation_id=event.operation_id,
        operation=effect.operation,
        route=event.route,
        policy_version=event.decision.policy_version,
        verdict=event.decision.verdict,
        reasons=event.decision.reasons,
        complete=effect.evidence.complete,
        paths=_paths(effect),
    )
