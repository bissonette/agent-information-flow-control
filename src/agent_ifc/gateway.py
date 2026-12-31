"""Policy boundary and receiver contract for local text-only operations.

The transport is trusted. It must bind exactly the supplied audience and bytes
and invoke the one-use permit immediately before its irreversible operation.
All metadata and receiver records belong to one trusted application.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol
from uuid import uuid4

from .audit import Receipt
from .core import Decision, Readers, Snapshot, SourceRef, Verdict, decide
from .core.provenance import Edge, Graph, Kind, Node


@dataclass(frozen=True, slots=True)
class Document:
    text: str = field(repr=False)
    version: str
    readers: Readers | None

    def __post_init__(self) -> None:
        if not isinstance(self.text, str):
            raise TypeError("expected document text")
        SourceRef("document", self.version, self.readers)


@dataclass(frozen=True, slots=True)
class Route:
    audience: Readers | None
    authorized: bool | None = True
    inference: bool = False

    def __post_init__(self) -> None:
        if self.audience is not None and not isinstance(self.audience, Readers):
            raise TypeError("invalid audience")
        if self.authorized is not None and type(self.authorized) is not bool:
            raise TypeError("invalid authorization")
        if type(self.inference) is not bool:
            raise TypeError("invalid route type")


@dataclass(frozen=True, slots=True)
class Delivery:
    run_id: str
    operation_id: str
    attempt_id: str
    route: str
    audience: Readers
    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Event:
    """Restricted audit metadata. Never expose the log as a public response."""

    operation_id: str
    attempt_id: str
    route: str
    node_id: str
    decision: Decision
    status: str


class NotDelivered(Exception):
    """Transport guarantees that no effect occurred. Eligible for one fresh check."""


class Transport(Protocol):
    def accept(self, effect: Delivery, permit: Callable[[], bool]) -> None: ...


class Receiver(Transport, Protocol):
    def records(self, run_id: str) -> tuple[tuple[Delivery, Receipt], ...]: ...


class MemoryReceiver:
    """Receiver-owned record of accepted effects for integration tests."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str], tuple[Delivery, Receipt]] = {}

    def accept(self, effect: Delivery, permit: Callable[[], bool]) -> None:
        key = (effect.run_id, effect.operation_id)
        if key in self._records:
            raise ValueError("operation already received")
        if not permit():
            return
        receipt = Receipt(effect.operation_id, effect.attempt_id, effect.route, uuid4().hex)
        self._records[key] = (effect, receipt)

    def records(self, run_id: str) -> tuple[tuple[Delivery, Receipt], ...]:
        return tuple(v for k, v in self._records.items() if k[0] == run_id)


class Directory:
    """One trusted scope. Updates are synchronous on the owning event loop."""

    def __init__(self, sources: Mapping[str, Document], routes: Mapping[str, Route],
                 policy_version: str) -> None:
        self.sources = dict(sources)
        self.routes = dict(routes)
        self.version = policy_version
        self.current = {
            (name, doc.version): doc.readers for name, doc in self.sources.items()
        }

    def at_read(self, graph: Graph, name: str) -> Node:
        """Freeze both the source ceiling and the rights active at this read."""
        doc = self.sources[name]
        live = self.current.get((name, doc.version))
        if live is None or doc.readers is None:
            # Preserve a known prohibition even if the other lookup failed.
            known = doc.readers if live is None else live
            ref = graph.source(SourceRef(name, doc.version, known))
            return graph.derive("partial_acl", (
                Edge(Kind.DATA, ref), Edge(Kind.STATE, graph.unknown()),
            ))
        return graph.source(SourceRef(name, doc.version, doc.readers.intersect(live)))

    def check(self, node: Node, route: str, *, inference: bool = False) -> Decision:
        target = self.routes[route]
        current = {
            root: self.current.get((root.source_id, root.version))
            for root in node.evidence.roots
        }
        in_scope = all(
            root.source_id in self.sources and self.sources[root.source_id].version == root.version
            for root in node.evidence.roots
        )
        return decide(Snapshot(node.evidence, target.audience, current,
                               target.authorized if target.inference == inference else False,
                               in_scope, self.version))


class Gateway:
    def __init__(self, directory: Directory, receiver: Transport) -> None:
        self.directory = directory
        self.receiver = receiver
        self.run_id = uuid4().hex
        self.events: list[Event] = []
        self.prepared: dict[str, Delivery] = {}

    def send(self, operation: str, route: str, text: str, node: Node) -> Decision:
        # Keep the original route binding, even across a confirmed non-delivery.
        bound = self.directory.routes[route]
        for retry in (False, True):
            attempt = uuid4().hex
            decision = self.directory.check(node, route)

            def record(status: str, result: Decision, attempt_id: str = attempt) -> None:
                self.events.append(Event(operation, attempt_id, route, node.id, result, status))

            if decision.verdict != Verdict.ALLOW:
                record("BLOCKED", decision)
                return decision
            if self.directory.routes[route] != bound:
                changed = Decision(Verdict.UNKNOWN, ("ROUTE_CHANGED",), decision.policy_version)
                record("BLOCKED", changed)
                return changed
            assert bound.audience is not None
            effect = Delivery(self.run_id, operation, attempt, route, bound.audience, text)
            record("PREPARED", decision)
            gate = _Permit(self.directory, route, node, bound)
            try:
                self.receiver.accept(effect, gate)
            except NotDelivered:
                if gate.decision is not None and gate.decision.verdict != Verdict.ALLOW:
                    record("BLOCKED", gate.decision)
                    return gate.decision
                record("NOT_DELIVERED", decision)
                if not retry:
                    continue
                raise
            except Exception:
                # A timeout may happen after a commit. Never repeat an ambiguous effect.
                record("UNCONFIRMED", decision)
                raise
            finally:
                gate.close()
                if gate.decision is not None and gate.decision.verdict == Verdict.ALLOW:
                    self.prepared[operation] = effect
            if gate.decision is None:
                record("TRANSPORT_ERROR", decision)
                raise RuntimeError("transport did not check its permit")
            status = "SUBMITTED" if gate.decision.verdict == Verdict.ALLOW else "BLOCKED"
            record(status, gate.decision)
            return gate.decision
        raise RuntimeError("attempt limit reached")


class _Permit:
    """Single-use late check. Adapters may not cache or forward this capability."""

    def __init__(self, directory: Directory, route: str, node: Node, bound: Route) -> None:
        self.directory = directory
        self.route = route
        self.node = node
        self.bound = bound
        self.decision: Decision | None = None
        self._open = True

    def close(self) -> None:
        self._open = False

    def __call__(self) -> bool:
        if not self._open:
            raise RuntimeError("permit expired")
        self.close()
        check = self.directory.check(self.node, self.route)
        if check.verdict == Verdict.ALLOW and self.directory.routes[self.route] != self.bound:
            check = Decision(Verdict.UNKNOWN, ("ROUTE_CHANGED",), check.policy_version)
        self.decision = check
        return check.verdict == Verdict.ALLOW
