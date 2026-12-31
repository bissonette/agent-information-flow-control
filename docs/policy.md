# Policy contract

The policy is pure. An ALLOW result explains a single snapshot. Never cache it
as a reusable credential. Runtime integrations should call `Job.dispatch` or
`Job.infer` so the final action goes through the gateway.

```python
from agent_ifc import Evidence, Readers, Snapshot, SourceRef, Verdict, decide

staff = Readers.of("author", "editor")
editor = Readers.of("editor")
a = SourceRef("ticket", "3", staff)
b = SourceRef("review", "1", editor)
snapshot = Snapshot(
    evidence=Evidence(frozenset({a, b})),
    audience=editor,
    current={a: staff, b: editor},
    authorized=True,
    in_scope=True,
    policy_version="review-v1",
)
assert decide(snapshot).verdict == Verdict.ALLOW
```

For each source the effective readers are the intersection of its original
ceiling, the readers at the actual read, and current rights on that version.
Every recipient must be in every effective set. The universal set is symbolic.
`Readers.of("*")` contains a single literal principal. `Readers.of()` contains
no principals. An empty audience cannot be dispatched.

| Verdict | Example reason | Transport |
|---|---|---|
| ALLOW | All grants, identities and dependencies are known | Eligible for a final check |
| DENY | AUDIENCE_TOO_BROAD, OUT_OF_SCOPE, UNAUTHORIZED | No call |
| UNKNOWN | INCOMPLETE_PROVENANCE, MISSING_CURRENT_RIGHTS, UNKNOWN_AUDIENCE | No call |

A known violation takes precedence over missing evidence. The decision retains
all relevant codes. Merging a known value with an unknown return preserves the gap.

## Investigate a decision

With a completed runtime result, select the event for a particular operation.

```python
event = next(e for e in result.events if e.status == "BLOCKED")
effect = result.graph.get(event.node_id)
for source in effect.evidence.roots:
    path = result.graph.path(effect, source)
    print([result.graph.get(node_id).operation for node_id in path])
```

Use these diagnostics only in a protected environment. The path shows one
shortest chain. Inspect each node's `parents` for alternative causes. Root
identifiers and graph shape can themselves reveal sensitive information.

## Operational semantics

- A JobSpec represents one proposed final delivery to one fixed route. Its
  `required` field is a receipt expectation, independent of authorization.
  Setting it to zero will flag an unexpected delivery after the fact. Deny a
  route with `Route(..., authorized=False)` when it must never be attempted.
- A trigger and input documents are pre-authorized by the host. A root may
  read only declared inputs and its trigger. A local worker receives passed
  values and its activation context. Named input reads are opt-in.
- A synchronous transform sees explicit text arguments and inherits the full
  job context. Trusted application logic supplies constants or separately
  registered inputs. Do not fetch hidden data inside a transform.
- An independent root is created only by the trusted plan. Validate the public
  trigger upstream. Resetting message history is insufficient.
- A receiver must check its permit just before the committed action and keep
  the audience immutable. An externally changing group requires transactional
  support at its destination. Unsupported bindings must stay disabled.
- A confirmed non-delivery permits one new attempt. A timeout is ambiguous.
  Check the receiver log before taking further action. Repeating Runtime.run
  creates a new run, with no cross-run deduplication. For local jobs that
  need a stable request key, see [SQLite workflow recovery](recovery.md).

## Delegating named reads

A parent can let an approved worker open a named input without first
reading its contents. All three conditions must hold at each hop.

1. The input appears in the root's `JobSpec.inputs` or in the immediate
   parent's own grant. A trigger alone gives no delegable authority.
2. The trusted host lists the input under that worker in
   `Runtime(..., delegate_inputs={"reviewer": ("application",)})`.
3. The caller passes `job.delegate("reviewer", grant_inputs=("application",))`.

The whole request is rejected before the callback if any name exceeds
either boundary. The grant expires at return. An intermediate worker that
received fewer permissions cannot restore omitted ones. Passing a value
as an argument still discloses its text to the worker. Restrict explicit
arguments in trusted application code.

An unused grant adds no data dependency. An actual read marks the worker
and its caller, including a return of an earlier constant or an exception.
The [child review demo](../examples/child_review.py) checks this using an
older public value and a separate scheduled job. Workers are trusted local
Python functions. They cannot invoke a provider or dispatch via the Job API.

## Bounding a chain of workers

The optional TOML fields below belong in an individual `[[jobs]]` table.
The same keyword arguments work on `JobSpec`.

```toml
max_delegations = 3
max_inferences = 0
```

The job and its descendants share a count for each operation. Each root
starts with fresh counters on every run. Failed calls, unknown names and
rejected requests consume attempts. An omitted limit means unlimited
attempts. Zero disables the operation. Exceeding a limit raises
`BudgetExceeded` before invoking the callback and records a provenance
node. The handler may catch it. Previously observed inputs remain in scope.
Limits count calls across the tree, including sibling calls. They do not
reserve CPU, token capacity, storage or wall-clock time.

## Explain a recorded decision

Use the original event object from a trusted runtime result. The following
snippet continues the [runtime example](../README.md#use-the-runtime).

```python
from agent_ifc import Kind, explain

for event in result.events:
    record = explain(result, event)
    print(record.operation_id, record.policy_version, record.verdict, record.reasons)
    for path in record.paths:
        print(path.source_id, path.version, path.input_index, path.operations)
        if Kind.RETURN in path.edges:
            print("The worker's final context reached this input")
```

The verdict and reasons are the ones recorded at the time, even if access
has since changed. A copied event or an event from a different run raises
`ValueError`. Object identity is a consistency check within the trusted host.
It cannot authenticate a result provided by another process.

Each path witnesses a source ID and version reaching a direct input of the
effect. Input positions start at zero. `edges[i]` connects `operations[i]`
to `operations[i + 1]`. The last edge is available as `kind`. If several
paths connect the same source version to that input, the explanation shows
one, preferring worker returns. It cannot establish that the text actually
contains any particular fact. `complete` describes provenance coverage.
Rights can still be unknown, and reasons apply to the entire decision.

`record.to_dict()` creates a JSON-compatible copy. It omits message bodies,
reader sets and runtime-generated node IDs. Restrict its audience like the
audit log. Source and route names, versions and the existence of a call
can all reveal private information. Use opaque identifiers.
