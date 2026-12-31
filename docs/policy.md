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
- A trigger and input documents are pre-authorized by the host. A job may
  access only declared inputs and its trigger. A local child receives only
  passed values, its activation context and local delegate capabilities.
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
  creates a new run, with no cross-run deduplication.
