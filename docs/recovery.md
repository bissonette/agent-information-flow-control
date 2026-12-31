# Recovering a local workflow after a crash

A public announcement is already in the mailbox when the process exits.
A private review has yet to start. Should the scheduler run both handlers
again? An independent receiver record can confirm the announcement even if
the application never got a reply. The review still needs fresh access checks.

The opt-in `SQLiteWorkflow` adapter stores the logical request and the final
local messages in one file. It supports two types of job.

- A **regular Python handler** can transform documents and delegate to trusted
  workers. Once it starts, recovery cannot safely reconstruct its progress.
  A durable claim prevents a second invocation.
- A **fixed copy** uses the built-in `deliver_input` handler. Its only effect
  is a transaction in this database. An interrupted read can be repeated.
  The delivery, exact audience, receipt and terminal status commit together.

## A minimal fixed copy

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_ifc import Document, JobSpec, Plan, Readers, Route, Runtime
from agent_ifc.adapters import SQLiteWorkflow, deliver_input

plan = Plan((
    JobSpec("release", "timer", ("notice",), "copy", "news", "public", max_inferences=0),
))


def app():
    return Runtime(
        sources={
            "timer": Document("tick", "1", Readers.all()),
            "notice": Document("Final at 18:00", "7", Readers.all()),
        },
        routes={"news": Route(Readers.all())},
        handlers={"copy": deliver_input},
    )


with TemporaryDirectory() as folder:
    path = Path(folder) / "schedule.sqlite"
    store = SQLiteWorkflow(path, domain="tournament")
    first = asyncio.run(store.start(app(), plan, key="final-42", revision="v1"))
    reopened = SQLiteWorkflow(path, domain="tournament")
    again = asyncio.run(reopened.resume(app(), plan, key="final-42", revision="v1"))
    assert first.ok and again.ok
    assert len(again.receipts) == 1 and again.receipts == first.receipts
```

The temporary directory is for demonstration. Use persistent private storage
for recovery. Assign the request key in the trusted scheduler before starting.
Keep that key across restarts. A new key describes a new request and can
cause another delivery. Register the built-in directly. A wrapper is an
ordinary handler even when it copies the built-in's name and annotations.

## Starting and resuming

1. Reauthorize the operator and document reads. Load the original plan,
   source versions and code. Install current access lists with `set_rights`
   before resuming. Never assume a stale snapshot is still valid.
2. Use `start` once for a new key. Use `inspect(key)` for a read-only report
   and `resume` for an existing key. Duplicate starts and missing keys fail.
   Only `PENDING` jobs are eligible. A regular handler is claimed before
   its trigger is read. A fixed copy still uses the normal trigger, source
   label, route, policy decision and one-use permit at the point of delivery.
3. Check both `result.report.ok` and `result.ok`. The first checks counts
   and routes against obligations. The second additionally requires every
   job to have a conclusive outcome. Records and receipts are in plan order.
   No historical document contents or full provenance graph are returned.

| Job state | What the local record establishes | Next resume |
|---|---|---|
| `PENDING` | No regular handler claimed it and no fixed outcome committed | Attempt with fresh checks |
| `STARTED` | A handler began or was about to begin, without a recorded effect | Leave unresolved |
| `COMMITTED` | The effect exists, handler completion is unconfirmed | Preserve receipt |
| `DELIVERED` | A fixed copy committed or a regular handler delivered and finished | Preserve receipt |
| `SKIPPED` | The handler finished without proposing a delivery | Retain outcome |
| `DENIED` | Policy stopped delivery | Retain denial |
| `UNKNOWN` | Policy had insufficient evidence | Retain hold, overall result stays unresolved |
| `FAILED` | A handler failed, possibly after its effect committed | Retain failure and any receipt |

A denied or skipped job can satisfy a zero-delivery obligation. A missing
required effect always fails reconciliation. Do not retry an uncertain
handler by changing its key. Investigate with an authorized operator.
Cancellation propagates. Inspect the stored state after cancellation.

Run `python -m examples.recovery` to see an abrupt exit after a regular
handler commits its schedule. A fresh process resumes the pending review
under narrower rights. The schedule keeps its original receipt.

## Boundaries

- The plan, trigger and input document contents, versions, label ceilings,
  routes, audiences, policy version, worker profiles, built-in selection and
  caller-supplied code revision must match. A digest checks configuration
  equality. It cannot authenticate a database or introspect Python code.
  Change the revision when handler behavior changes.
- Use one domain per file and a dedicated workflow database. The ordinary
  `SQLiteReceiver` format is separate. Neither format migrates the other.
  A lock conflict or damaged file may raise `AdapterError`. Reopen the
  original file and inspect the same key. Missing or inconsistent receipts
  cannot authorize a resend. Restoring an old backup can invalidate history.
- The host and storage are trusted. Protect keys, digests, reports, the
  plaintext database, temporary journals and backups. No per-reader ACL is
  implemented inside SQLite. The operator report checks receipt structure
  and route binding. It cannot detect arbitrary edits to stored text.
- Set `max_inferences=0` on every job. Do not supply a custom receiver.
  External email, model inference, file writes and other out-of-band
  effects are outside this mode. A regular handler must confine its effects
  to the Job API. Shared database availability and whole-plan validation
  can affect sibling jobs. Use separate files and schedules when independent
  failure domains matter.

## Crash experiment

Each strategy was run against eight deliberately chosen crash points with
two required messages per request. A disposable process exited immediately
before or after dispatch of the first or the second job. Both execution
orders were used. A separate reader compared the actual delivery rows
before and after recovery, including operation, text, audience, destination
and receipt identity.

| Restart method | Extra deliveries | Missing deliveries | Requests with one of each message |
|---|---:|---:|---:|
| Fresh run with SQLiteReceiver | 8 | 0 | 2/8 |
| Resume with ordinary handlers | 0 | 4 | 4/8 |
| Resume with fixed copies | 0 | 0 | 8/8 |

The fresh attempt alone passed reconciliation every time. Looking across
both attempts revealed the duplicates. All eight interrupted regular handlers
had unconfirmed completion, including four whose effects were recorded. The
fixed copy has no application callback to finish after the local transaction.
Its result applies only to this restricted operation.

The [original protocol](https://github.com/bissonette/agent-information-flow-control/blob/5bc3d7334482b94e5bcc7f9c3a962f67a9466cb9/benchmarks/recovery-protocol.md)
and [initial observations](../benchmarks/results/recovery.json) motivated
the [follow-up protocol](https://github.com/bissonette/agent-information-flow-control/blob/727975a04aa408ceec1cf3edb88560e2156cb929/benchmarks/fixed-protocol.md).
The [fixed-copy observations](../benchmarks/results/fixed.json) reuse the
same cases. This is a targeted regression experiment. It does not estimate
real failure rates or establish exactly-once execution for arbitrary code.

```bash
python -m benchmarks.recovery --verify
python -m benchmarks.recovery --fixed --verify
```

Add `--json` to inspect every trial. The [rollback test](../tests/test_workflow_rollback.py)
also kills a writer after SQLite has flushed uncommitted pages to disk.
The [fixed delivery tests](../tests/test_fixed_recovery.py) cover revocation,
competing calls, failed inserts and inconsistent receipts.
