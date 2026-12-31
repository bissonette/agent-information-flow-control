"""Execution of explicitly independent jobs inside one trusted application.

References are capabilities checked by identity within one active job. Handlers,
transforms, recipients and the dispatcher are trusted Python code. Models never
receive these objects, a raw transport or authority to register new jobs.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import TypeAlias
from uuid import uuid4

from .audit import Obligation, Receipt, Report, reconcile
from .core import Decision, Readers, SourceRef, Verdict
from .core.provenance import Edge, Graph, Kind, Node
from .gateway import (
    Delivery,
    Directory,
    Document,
    Event,
    Gateway,
    MemoryReceiver,
    Receiver,
    Route,
    Transport,
)
from .plan import JobSpec, Plan


@dataclass(frozen=True, slots=True, eq=False)
class Value:
    """A local opaque reference. Constructing a look-alike grants no access."""

    node_id: str


@dataclass(frozen=True, slots=True)
class Result:
    run_id: str
    graph: Graph = field(repr=False)
    events: tuple[Event, ...]
    decisions: tuple[Decision, ...]
    deliveries: tuple[Delivery, ...] = field(repr=False)
    receipts: tuple[Receipt, ...]
    report: Report
    failures: tuple[str, ...]
    mismatches: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """All expected effects matched and no job failed."""
        return self.report.ok and not self.failures and not self.mismatches


Transform: TypeAlias = Callable[[tuple[str, ...]], str]
Handler: TypeAlias = Callable[["Job"], Awaitable[None]]
Delegate: TypeAlias = Callable[["Job", tuple[Value, ...]], Value]


def _input_names(names: tuple[str, ...]) -> frozenset[str]:
    if type(names) is not tuple or not all(type(name) is str for name in names):
        raise TypeError("expected a tuple of input names")
    unique = frozenset(names)
    if len(unique) != len(names):
        raise ValueError("duplicate delegated input")
    return unique


class FlowBlocked(PermissionError):
    """Raised before a prohibited or unverifiable inference request."""

    def __init__(self, decision: Decision) -> None:
        super().__init__("inference was not permitted")
        self.decision = decision


class BudgetExceeded(RuntimeError):
    """A root job has exhausted its attempt limit for this operation."""

    def __init__(self, resource: str, limit: int, node_id: str) -> None:
        super().__init__(f"max_{resource} exhausted")
        self.resource = resource
        self.limit = limit
        self.node_id = node_id


@dataclass(slots=True)
class _Run:
    graph: Graph
    gateway: Gateway
    delegates: Mapping[str, Delegate]
    delegate_inputs: Mapping[str, frozenset[str]]
    decisions: list[Decision] = field(default_factory=list)


class Job:
    """Bound to a single invocation. Use Runtime.run to create root jobs."""

    def __init__(
        self, run: _Run, spec: JobSpec, activation: Node, *,
        parent: Job | None = None, grants: frozenset[str] = frozenset(),
    ) -> None:
        self._run = run
        self._spec = spec
        self._context = activation
        self._child = parent is not None
        self._inputs = grants if self._child else frozenset(spec.inputs)
        self._attempts: dict[str, int] = (
            parent._attempts if parent is not None else {"delegations": 0, "inferences": 0}
        )
        self._values: dict[Value, tuple[str, Node]] = {}
        self._closed = False
        self._attempted = False

    def _active(self) -> None:
        if self._closed:
            raise RuntimeError("job has ended")

    def _charge(self, resource: str, limit: int | None) -> None:
        """Charge before validation or callbacks. Failed attempts are never refunded."""
        self._active()
        if limit is None:
            return
        if self._attempts[resource] >= limit:
            node = self._step(f"budget_exhausted.{resource}")
            raise BudgetExceeded(resource, limit, node.id)
        self._attempts[resource] += 1

    def _close(self) -> None:
        self._closed = True
        self._values.clear()

    def _resolve(self, value: Value) -> tuple[str, Node]:
        self._active()
        if type(value) is not Value or value not in self._values:
            raise ValueError("foreign or invalid value")
        return self._values[value]

    def _remember(self, text: str, node: Node) -> Value:
        if type(text) is not str:
            raise TypeError("transforms must return plain text")
        value = Value(node.id)
        self._values[value] = (text, node)
        return value

    def _step(self, operation: str, *edges: Edge) -> Node:
        self._active()
        self._context = self._run.graph.derive(
            operation, (Edge(Kind.CONTEXT, self._context), *edges)
        )
        return self._context

    def _extract(self, values: tuple[Value, ...]) -> tuple[tuple[str, ...], tuple[Edge, ...]]:
        records = [self._resolve(v) for v in values]
        return tuple(v[0] for v in records), tuple(Edge(Kind.DATA, v[1]) for v in records)

    def input(self, name: str) -> Value:
        """Read a pre-authorized local input. Reading raises the whole job context."""
        self._active()
        if name not in self._inputs and (self._child or name != self._spec.trigger):
            raise PermissionError("input not declared")
        directory = self._run.gateway.directory
        doc = directory.sources[name]
        source = directory.at_read(self._run.graph, name)
        self._step("read", Edge(Kind.DATA, source))
        return self._remember(doc.text, source)

    def inspect(self, value: Value) -> str:
        """For trusted local code only. Even a branch on a boolean keeps its roots."""
        text, node = self._resolve(value)
        self._step("inspect", Edge(Kind.CONTROL, node))
        return text

    def unknown(self) -> Value:
        """Record a gap such as untracked memory without admitting its payload."""
        self._active()
        node = self._run.graph.unknown()
        self._step("missing", Edge(Kind.STATE, node))
        return self._remember("", node)

    def generate(self, transform: Transform, *values: Value) -> Value:
        """Pure, local transformation. No network, new reads or external state."""
        texts, edges = self._extract(values)
        self._step("generate", *edges)
        text = transform(texts)
        return self._remember(text, self._step("output"))

    def delegate(
        self, name: str, *values: Value, grant_inputs: tuple[str, ...] = ()
    ) -> Value:
        """Delegate to a registered local worker in the same trust domain.

        Named reads require the caller's authority, the worker's registered
        profile and an explicit grant at each hop. The child has no provider
        or delivery permissions. Reads influence even an error return.
        """
        self._charge("delegations", self._spec.max_delegations)
        if name not in self._run.delegates:
            raise PermissionError("worker not registered")
        grants = _input_names(grant_inputs)
        if grants and not (
            grants <= self._inputs and grants <= self._run.delegate_inputs.get(name, frozenset())
        ):
            raise PermissionError("delegated input not authorized")
        texts, edges = self._extract(values)
        spawn = self._run.graph.derive("delegate", (Edge(Kind.SPAWN, self._context), *edges))
        child = Job(self._run, self._spec, spawn, parent=self, grants=grants)
        args = tuple(child._remember(t, e.parent) for t, e in zip(texts, edges, strict=True))
        try:
            returned = self._run.delegates[name](child, args)
            text, node = child._resolve(returned)
            result = self._step("return", Edge(Kind.RETURN, child._context), Edge(Kind.DATA, node))
            return self._remember(text, result)
        except BaseException:
            self._step("worker_failed", Edge(Kind.RETURN, child._context))
            raise
        finally:
            child._close()

    def infer(self, route: str, fn: Transform, *values: Value) -> Value:
        """Gate the full context before an approved, stateless model adapter.

        The trusted application binds fn to route. fn must send exactly its
        arguments and no hidden private state. Inference is logged separately.
        """
        self._charge("inferences", self._spec.max_inferences)
        gateway = self._run.gateway
        if self._child or route not in gateway.directory.routes:
            raise PermissionError("provider not registered for this job")
        texts, edges = self._extract(values)
        node = self._step("inference", *edges)
        decision = gateway.directory.check(node, route, inference=True)
        allowed = decision.verdict == Verdict.ALLOW
        gateway.events.append(Event(self._spec.name, uuid4().hex, route, node.id,
                                    decision, "INFERENCE" if allowed else "BLOCKED_INFERENCE"))
        if not allowed:
            raise FlowBlocked(decision)
        text = fn(texts)
        return self._remember(text, self._step("model_return", Edge(Kind.RETURN, node)))

    async def dispatch(self, value: Value) -> Decision:
        """At most one proposed delivery per root, to its fixed destination."""
        self._active()
        if self._child or self._attempted:
            raise PermissionError("no remaining dispatch authority")
        text, data = self._resolve(value)
        self._attempted = True
        node = self._run.graph.derive("dispatch", (
            Edge(Kind.DATA, data), Edge(Kind.CONTROL, self._context),
        ))
        decision = self._run.gateway.send(self._spec.name, self._spec.route, text, node)
        self._run.decisions.append(decision)
        return decision


class Runtime:
    """One trusted directory and a registry of stateless local handlers."""

    def __init__(
        self,
        sources: Mapping[str, Document],
        routes: Mapping[str, Route],
        handlers: Mapping[str, Handler],
        *,
        delegates: Mapping[str, Delegate] | None = None,
        delegate_inputs: Mapping[str, tuple[str, ...]] | None = None,
        receiver: Receiver | None = None,
        policy_version: str = "v1",
    ) -> None:
        if not all(isinstance(d, Document) for d in sources.values()):
            raise TypeError("expected documents")
        if not all(isinstance(r, Route) for r in routes.values()):
            raise TypeError("expected routes")
        if not isinstance(policy_version, str) or not policy_version.strip():
            raise ValueError("invalid policy version")
        self._directory = Directory(sources, routes, policy_version)
        self._handlers = dict(handlers)
        self._delegates = dict(delegates or {})
        self._delegate_inputs: dict[str, frozenset[str]] = {}
        if delegate_inputs is not None:
            if not isinstance(delegate_inputs, Mapping):
                raise TypeError("expected worker input profiles")
            for worker, names in delegate_inputs.items():
                profile = _input_names(names)
                if worker not in self._delegates or not profile.issubset(self._directory.sources):
                    raise ValueError("unknown worker or input in profile")
                self._delegate_inputs[worker] = profile
        self._receiver = receiver

    def set_rights(self, source_id: str, version: str, readers: Readers | None) -> None:
        """Trusted administrative update for an already registered version."""
        ref = SourceRef(source_id, version, readers)
        key = (ref.source_id, ref.version)
        if key not in self._directory.current:
            raise KeyError("unknown source version")
        self._directory.current[key] = readers

    def set_route(self, name: str, route: Route) -> None:
        if name not in self._directory.routes or not isinstance(route, Route):
            raise ValueError("invalid route update")
        self._directory.routes[name] = route

    async def _invoke(self, run: _Run, spec: JobSpec) -> None:
        activation = self._directory.at_read(run.graph, spec.trigger)
        job = Job(run, spec, activation)
        try:
            async with asyncio.timeout(spec.timeout):
                await self._handlers[spec.handler](job)
        finally:
            job._close()

    async def _run_claimed(self, spec: JobSpec, sink: Transport) -> Decision | None:
        """One validated, durably claimed job. Its local store reconciles the full plan."""
        gateway = Gateway(self._directory, sink)
        run = _Run(Graph(), gateway, self._delegates, self._delegate_inputs)
        await self._invoke(run, spec)
        if run.decisions:
            return run.decisions[0]
        if gateway.events:
            raise RuntimeError("dispatch did not produce a decision")
        return None

    async def run(self, plan: Plan) -> Result:
        """Execute all roots independently. A caller cancellation still propagates."""
        if not isinstance(plan, Plan):
            raise TypeError("expected a Plan")
        plan.validate(self._handlers, self._directory.sources, self._directory.routes)
        obligations = tuple(Obligation(j.name, j.route, j.required) for j in plan.jobs)
        receiver = self._receiver if self._receiver is not None else MemoryReceiver()
        gateway = Gateway(self._directory, receiver)
        run = _Run(Graph(), gateway, self._delegates, self._delegate_inputs)
        outcomes = await asyncio.gather(
            *(self._invoke(run, job) for job in plan.jobs), return_exceptions=True
        )
        failures = tuple(
            job.name for job, outcome in zip(plan.jobs, outcomes, strict=True)
            if isinstance(outcome, BaseException)
        )
        records = receiver.records(gateway.run_id)
        receipts = tuple(receipt for _, receipt in records)
        mismatches = tuple(
            receipt.operation_id for effect, receipt in records
            if gateway.prepared.get(receipt.operation_id) != effect
            or effect.route != receipt.route or effect.attempt_id != receipt.attempt_id
        )
        return Result(
            gateway.run_id, run.graph, tuple(gateway.events), tuple(run.decisions),
            tuple(effect for effect, _ in records), receipts, reconcile(obligations, receipts),
            failures, mismatches,
        )
