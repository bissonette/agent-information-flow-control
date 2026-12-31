"""Receipt-based recovery for independent local jobs, with no reclaim of started work."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

from ..audit import Obligation, Receipt, Report, reconcile
from ..core import Readers, Verdict
from ..gateway import Delivery, Route
from ..plan import JobSpec, Plan, _check_code
from ..runtime import Job, Runtime
from ._errors import AdapterError
from .sqlite import _INSERT, _SCHEMA, _decode, _encode, _SQLiteStore

_WORKFLOWS = """CREATE TABLE workflows (
    key TEXT PRIMARY KEY NOT NULL,
    domain TEXT NOT NULL,
    run_id TEXT NOT NULL UNIQUE,
    binding TEXT NOT NULL,
    manifest TEXT NOT NULL
)"""
_JOBS = """CREATE TABLE jobs (
    run_id TEXT NOT NULL,
    name TEXT NOT NULL,
    state TEXT NOT NULL,
    PRIMARY KEY (run_id, name)
)"""


class JobState(StrEnum):
    PENDING = "PENDING"
    STARTED = "STARTED"
    COMMITTED = "COMMITTED"
    DELIVERED = "DELIVERED"
    SKIPPED = "SKIPPED"
    DENIED = "DENIED"
    UNKNOWN = "UNKNOWN"
    FAILED = "FAILED"


async def deliver_input(job: Job) -> None:
    """Copy one declared document via the normal IFC checks, with no user callback."""
    (name,) = job._spec.inputs
    await job.dispatch(job.input(name))


@dataclass(frozen=True, slots=True)
class JobRecord:
    name: str
    route: str
    required: int
    state: JobState
    receipt: Receipt | None


@dataclass(frozen=True, slots=True)
class WorkflowReport:
    """Operator-only metadata in plan order. A receipt cannot prove handler completion."""

    key: str
    jobs: tuple[JobRecord, ...]
    report: Report

    @property
    def receipts(self) -> tuple[Receipt, ...]:
        return tuple(j.receipt for j in self.jobs if j.receipt is not None)

    @property
    def ok(self) -> bool:
        complete = {JobState.DELIVERED, JobState.SKIPPED, JobState.DENIED}
        return self.report.ok and all(j.state in complete for j in self.jobs)


def _members(readers: Readers | None) -> str | list[str] | None:
    if readers is None:
        return None
    return "all" if readers.is_all else sorted(readers.members)


def _binding(runtime: Runtime, plan: Plan, revision: str) -> tuple[str, str]:
    """Bind immutable configuration. Live source rights are read afresh by each job."""
    if not isinstance(runtime, Runtime) or not isinstance(plan, Plan):
        raise TypeError("expected a Runtime and a Plan")
    directory = runtime._directory
    plan.validate(runtime._handlers, directory.sources, directory.routes)
    _check_code("revision", revision)
    if runtime._receiver is not None:
        raise ValueError("the workflow must be the sole receiver")
    if any(job.max_inferences != 0 for job in plan.jobs):
        raise ValueError("local recovery requires max_inferences=0")
    fixed = [j for j in plan.jobs if runtime._handlers[j.handler] is deliver_input]
    if any(len(j.inputs) != 1 for j in fixed):
        raise ValueError("deliver_input requires exactly one input")
    names = {name for job in plan.jobs for name in (job.trigger, *job.inputs)}
    sources = {}
    for name in names:
        doc = directory.sources[name]
        sources[name] = (doc.version, _members(doc.readers), doc.text)
    routes = {job.route: directory.routes[job.route] for job in plan.jobs}
    targets = {
        name: (_members(r.audience), r.authorized, r.inference) for name, r in routes.items()
    }
    manifest = json.dumps([
        (j.name, j.route, j.required, _members(routes[j.route].audience)) for j in plan.jobs
    ])
    settings = (
        revision, directory.version, asdict(plan), sources, targets, sorted(runtime._delegates),
        {k: sorted(v) for k, v in runtime._delegate_inputs.items()},
    )
    # An equality check for configuration drift, not authentication of the file.
    # Bind operation semantics independently of caller-provided names and revisions.
    # Preserve the original encoding for plans containing only ordinary callbacks.
    configuration = (settings, [j.name for j in fixed]) if fixed else settings
    try:
        content = json.dumps(configuration, sort_keys=True, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        # The encoding exception holds the entire configuration in its .object.
        pass
    else:
        return hashlib.sha256(content).hexdigest(), manifest
    raise ValueError("configuration contains invalid Unicode")


def _report(db: sqlite3.Connection, key: str, run_id: str, manifest: str) -> WorkflowReport:
    states = {
        name: JobState(value)
        for name, value in db.execute("SELECT name, state FROM jobs WHERE run_id=?", (run_id,))
    }
    effects = {}
    for name, attempt, route, audience, kind, receipt in db.execute(
        "SELECT operation_id, attempt_id, route, audience, typeof(body), receipt_id "
        "FROM deliveries WHERE run_id=?", (run_id,)
    ):
        if kind != "text":
            raise ValueError("invalid delivery")
        effects[name] = (_members(_decode(audience)), Receipt(name, attempt, route, receipt))
    jobs = []
    obligations = []
    receipts = []
    for name, target, required, audience in json.loads(manifest):
        state = states.pop(name)
        obligations.append(Obligation(name, target, required))
        effect = effects.pop(name, None)
        if effect is not None:
            recipients, proof = effect
            if recipients != audience or proof.route != target or state not in (
                JobState.DELIVERED, JobState.COMMITTED, JobState.FAILED
            ):
                raise ValueError("unexpected delivery")
            receipts.append(proof)
        elif state in (JobState.DELIVERED, JobState.COMMITTED):
            raise ValueError("missing receipt")
        jobs.append(JobRecord(name, target, required, state, effect[1] if effect else None))
    if not jobs or states or effects:
        raise ValueError("unexpected workflow records")
    return WorkflowReport(key, tuple(jobs), reconcile(obligations, receipts))


def _transition(
    db: sqlite3.Connection, run_id: str, name: str, before: JobState, after: JobState
) -> bool:
    changed = db.execute(
        "UPDATE jobs SET state=? WHERE run_id=? AND name=? AND state=?",
        (after.value, run_id, name, before.value),
    )
    return changed.rowcount == 1


@dataclass(slots=True)
class _Sink:
    """The state update, local effect and receipt share the final permit transaction."""

    store: SQLiteWorkflow
    run_id: str
    spec: JobSpec
    route: Route
    runtime: Runtime
    fixed: bool
    committed: bool = False

    def accept(self, effect: Delivery, permit: Callable[[], bool]) -> None:
        if (
            effect.operation_id != self.spec.name or effect.route != self.spec.route
            or effect.audience != self.route.audience or self.committed
            or self.runtime._directory.routes[self.spec.route] != self.route
        ):
            raise AdapterError("delivery outside the original binding")
        row = (
            self.run_id, self.spec.name, effect.attempt_id, effect.route,
            _encode(effect.audience), effect.text, uuid4().hex,
        )

        def commit(db: sqlite3.Connection) -> bool:
            before = JobState.PENDING if self.fixed else JobState.STARTED
            after = JobState.DELIVERED if self.fixed else JobState.COMMITTED
            if not _transition(db, self.run_id, self.spec.name, before, after):
                raise ValueError("job has no open claim")
            if permit() is not True:
                db.rollback()
                return False
            db.execute(_INSERT, row)
            return True

        self.committed = self.store._transaction(commit, write=True)


class SQLiteWorkflow(_SQLiteStore):
    """Single-domain local mailbox with explicit start, inspection and pending-only resume."""

    _version = 2
    _tables = (_WORKFLOWS, _JOBS, _SCHEMA)
    _recover_on_read = True

    def __init__(self, path: Path, *, domain: str) -> None:
        _check_code("domain", domain)
        self._domain = domain
        super().__init__(path)

    def _lookup(self, db: sqlite3.Connection, key: str) -> tuple[str, str, str]:
        row = db.execute(
            "SELECT run_id, binding, manifest FROM workflows WHERE key=? AND domain=?",
            (key, self._domain),
        ).fetchone()
        if row is None or not all(type(v) is str and v for v in row):
            raise ValueError("unrecognized workflow")
        return row[0], row[1], row[2]

    def inspect(self, key: str) -> WorkflowReport:
        """Read a consistent summary without loading message bodies or running handlers."""
        _check_code("key", key)

        def read(db: sqlite3.Connection) -> WorkflowReport:
            run_id, _, manifest = self._lookup(db, key)
            return _report(db, key, run_id, manifest)

        return self._transaction(read)

    async def start(
        self, runtime: Runtime, plan: Plan, *, key: str, revision: str
    ) -> WorkflowReport:
        """Register a new logical request. Reusing an existing key is an error."""
        return await self._execute(runtime, plan, key, revision, create=True)

    async def resume(
        self, runtime: Runtime, plan: Plan, *, key: str, revision: str
    ) -> WorkflowReport:
        """Continue an existing request. Never take over an already claimed job."""
        return await self._execute(runtime, plan, key, revision, create=False)

    async def _execute(
        self, runtime: Runtime, plan: Plan, key: str, revision: str, *, create: bool
    ) -> WorkflowReport:
        _check_code("key", key)
        binding, manifest = _binding(runtime, plan, revision)
        routes = dict(runtime._directory.routes)

        def register(db: sqlite3.Connection) -> tuple[str, WorkflowReport]:
            if create:
                if db.execute(
                    "SELECT 1 FROM workflows WHERE domain<>? LIMIT 1", (self._domain,)
                ).fetchone():
                    raise ValueError("wrong domain")
                identifier = uuid4().hex
                db.execute(
                    "INSERT INTO workflows VALUES (?, ?, ?, ?, ?)",
                    (key, self._domain, identifier, binding, manifest),
                )
                db.executemany(
                    "INSERT INTO jobs VALUES (?, ?, ?)",
                    [(identifier, j.name, JobState.PENDING.value) for j in plan.jobs],
                )
            identifier, saved, expected = self._lookup(db, key)
            if (saved, expected) != (binding, manifest):
                raise ValueError("workflow configuration changed")
            return identifier, _report(db, key, identifier, expected)

        run_id, previous = self._transaction(register, write=create)
        pending = {j.name for j in previous.jobs if j.state == JobState.PENDING}
        if not pending:
            return previous
        outcomes = await asyncio.gather(*(
            self._run_job(runtime, run_id, spec, routes[spec.route])
            for spec in plan.jobs if spec.name in pending
        ), return_exceptions=True)
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                raise outcome
        return self.inspect(key)

    async def _run_job(self, runtime: Runtime, run_id: str, spec: JobSpec, route: Route) -> None:
        fixed = runtime._handlers[spec.handler] is deliver_input

        def claim_or_check(db: sqlite3.Connection) -> bool:
            if fixed:
                # Another invocation may have completed since registration.
                # The conditional update inside accept remains authoritative.
                return db.execute(
                    "SELECT 1 FROM jobs WHERE run_id=? AND name=? AND state=?",
                    (run_id, spec.name, JobState.PENDING.value),
                ).fetchone() is not None
            return _transition(db, run_id, spec.name, JobState.PENDING, JobState.STARTED)

        if not self._transaction(claim_or_check, write=not fixed):
            # A concurrent caller already took responsibility for this root.
            return
        # A fixed copy cannot invoke application code. Until the single transaction
        # commits, its only work is a read of immutable inputs and local IFC checks.
        sink = _Sink(self, run_id, spec, route, runtime, fixed)
        try:
            decision = await runtime._run_local(spec, sink)
        except Exception as error:
            if fixed and isinstance(error, AdapterError):
                # Leave an uncommitted copy pending on a storage error.
                raise
            # Callback exceptions may contain private data. Preserve a committed receipt.
            final = JobState.FAILED
        else:
            if decision is None:
                final = JobState.SKIPPED
            else:
                final = {
                    Verdict.ALLOW: JobState.DELIVERED,
                    Verdict.DENY: JobState.DENIED,
                    Verdict.UNKNOWN: JobState.UNKNOWN,
                }[decision.verdict]
            if sink.committed != (final == JobState.DELIVERED):
                final = JobState.FAILED

        if fixed and sink.committed:
            return

        def finish(db: sqlite3.Connection) -> None:
            current = JobState.COMMITTED if sink.committed else JobState.STARTED
            if fixed:
                current = JobState.PENDING
            if not _transition(db, run_id, spec.name, current, final):
                raise ValueError("unexpected job state")

        self._transaction(finish, write=True)
