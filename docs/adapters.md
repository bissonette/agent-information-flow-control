# Optional integrations

## Local SQLite mailbox

For applications that need to inspect accepted local effects after a restart,
pass `receiver=SQLiteReceiver(path)` when constructing a Runtime. The parent
directory must already exist and be private to the application.

```python
from pathlib import Path

from agent_ifc.adapters import SQLiteReceiver

mailbox = SQLiteReceiver(Path("mailbox.sqlite"))
for run_id in mailbox.run_ids():
    records = mailbox.records(run_id)
    print(len(records))  # Keep even these counts inside the trusted service.
```

The receiver takes a write lock, rejects an existing run and operation pair,
then asks the gateway for a fresh permit immediately before inserting the
exact text, audience and receipt together. A denied permit writes nothing.
A lock conflict fails promptly. Inspect the records before deciding what
to do after an interrupted operation. The mailbox lists only runs with at
least one committed delivery. It cannot reconstruct an entire plan, an
uncommitted job, or the full decision log.

**The database stores plaintext.** Keep the file, its directory, temporary
journals and backups inside the same trust boundary. Anyone with file access
can read all records. This is a local destination with one trusted operator.
Its receipts confirm acceptance into SQLite only. Starting a new run gets
a new identifier and can produce another delivery. See the [recovery and
rollback tests](../tests/test_sqlite_receiver.py).

## Local workflow recovery

Use [SQLiteWorkflow](recovery.md) with a dedicated database when a trusted
scheduler needs to resume an interrupted request. It preserves prior receipts
and rechecks rights on pending jobs. The built-in `deliver_input` copies
one approved input through the normal gateway. General callbacks keep their
claims even after interruption. See the [crash demo](../examples/recovery.py).

## LangGraph

Install with `python -m pip install -e ".[langgraph]"`. Inside a registered job
the helper runs a linear graph of trusted synchronous transformations.

```python
from agent_ifc.adapters import run_langgraph

async def normalize(job):
    source = job.input("notes")
    summary = run_langgraph(
        job, source,
        steps=(lambda texts: texts[0].strip(), lambda texts: texts[0].upper()),
    )
    await job.dispatch(summary)
```

Only opaque references enter the graph state. The helper does not accept a
custom graph, persistent checkpoints or tracing callbacks. Disable external
tracing and framework debugging. This integration does not mediate arbitrary
tools in an existing graph.

## Local Ollama

An inference endpoint sees the prompt. Register a separate model audience.
A deployment must establish that its local daemon uses approved local models,
cannot send private data elsewhere and does not retain prompts unexpectedly.
This optional example makes an actual loopback request only if called.

```python
from agent_ifc import Readers, Route
from agent_ifc.adapters import LocalOllama

model_route = Route(Readers.of("local-model"), inference=True)
model = LocalOllama("qwen2.5:7b")

async def summarize(job):
    prompt = job.input("instruction")
    document = job.input("notes")
    answer = model.infer(job, "model", prompt, document)
    await job.dispatch(answer)
```

Register `model_route` as `model` in the same Runtime as the delivery route.
Both source labels and the trigger must permit disclosure to the model. The
answer retains its input restrictions and is checked separately on dispatch.
Format the raw prompt for the selected model. The adapter sends joined inputs
to the fixed loopback endpoint with streaming disabled. It has a socket timeout,
a 1 MiB request cap and a 4 MiB response cap. It does not follow redirects.

This is synchronous I/O. Use dedicated execution resources for independent jobs
that need latency isolation. Tests replace HTTP with synthetic responses and
do not validate a deployed daemon.

For measurement, use `answer, usage = model.infer_measured(job, "model", prompt)`
in place of `infer`. The adapter requires response counters and reports
`usage.prompt_tokens`, `usage.completion_tokens` and `usage.duration_ns`.
Keep these counters private whenever input size or timing could reveal a
secret. See the [synthetic model study](experiments.md) for a complete run.

## Custom receivers

Implement the [Receiver protocol](../src/agent_ifc/gateway.py). Keep sensitive
bodies in restricted storage and expose records only to an authorized verifier.
Bind the precise text and audience from the immutable delivery object. Invoke
the permit once in the same synchronous operation before the effect. Do not
store it for later. Never emit anything if it returns false. Raise
`NotDelivered` only if no effect could have occurred. Other errors receive
no automatic retry. Stable receiver-issued receipt IDs must identify actual
effects within a run. See [gateway tests](../tests/test_gateway.py) for
revocation, late audience changes, lost replies and duplicate attempts.
