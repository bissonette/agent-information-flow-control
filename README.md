# Agent IFC

[![CI](https://github.com/bissonette/agent-information-flow-control/actions/workflows/ci.yml/badge.svg)](https://github.com/bissonette/agent-information-flow-control/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-326891)
![Status: experimental](https://img.shields.io/badge/status-experimental-8250df)

**Information flow control for Python agent workflows.** Track which sources could
influence a decision, check who may receive the result, and catch missing deliveries
when an independent job fails. The core runs entirely on the standard library.

Consider an assistant with access to private tournament applications and a public
schedule. The same message, *Final at 18:00*, can have two different outcomes.

| What caused the action? | Expected outcome |
|---|---|
| A scheduled release reads only approved public inputs | Publish once |
| A worker publishes the same text only if one applicant was admitted | Block the dispatch |
| A private review fails while the scheduled release is running | Still publish once |
| An editor returns text with missing provenance | Hold the dispatch as `UNKNOWN` |

The second case discloses a private decision through the existence of a message.
The third can disclose it through **absence**. An outbound policy check alone
cannot see a missing call. Agent IFC also compares planned obligations against
a receiver's records.

## Try it locally

```bash
git clone https://github.com/bissonette/agent-information-flow-control.git
cd agent-information-flow-control
python -m pip install -e .
python examples/tournament.py
```

The [example](examples/tournament.py) loads a [TOML plan](examples/tournament.toml)
and uses a local receiver. It requires no API key or running model.

```text
digest ALLOW SUBMITTED
announcement ALLOW SUBMITTED
conditional DENY BLOCKED
Confirmed deliveries: 2
```

Run `python -m examples.explain` to investigate a [blocked handoff](examples/explain.py).
The operator sees which private source influenced the decision. When the editor
fails, even the public fallback *Review delayed* would reveal a private event.
The gateway blocks that fallback. The receiver still confirms one independent
schedule announcement in each run.

For the reverse direction, run `python -m examples.child_review`. Only the
last worker can influence this example through a private read. Its parent
ignores the response and tries to send a message prepared before delegation.
The [demo](examples/child_review.py) reopens a temporary SQLite mailbox to
verify that the separate calendar announcement arrived once in each case.

```text
unused  candidate=ALLOW  scheduled=1
read    candidate=DENY   scheduled=1
error   candidate=DENY   scheduled=1
```

The [child-only study](docs/child-study.md) follows this example through 18
scenarios. The runtime stopped all 18 forbidden proposals. It also withheld
4 of 32 required messages, all from one calendar workflow. A separate timer
restored those deliveries. In an offline replay, dropping the worker's final
context would allow 10 forbidden proposals through.

## What if the process exits just after sending?

Run `python -m examples.recovery`. A disposable process writes a schedule
into SQLite, then exits before the handler returns. On restart the original
receipt survives. Access to the pending private review has changed, so the
gateway stops the second message.

```text
reopened  release=COMMITTED  review=PENDING  receipts=1
resumed   release=COMMITTED  review=DENIED  receipts=1
repeated  release=COMMITTED  review=DENIED  receipts=1
```

In the [crash experiment](docs/recovery.md#crash-experiment), starting over
produced eight extra deliveries. Preserving claims stopped duplicates but
left four interrupted handlers without a delivery. For pre-approved text,
the built-in [`deliver_input`](docs/recovery.md#a-minimal-fixed-copy) commits
the message, receipt and terminal status together. It delivered both messages
once in all eight cases. This mode is limited to the local SQLite destination.

## What changed when the tasks ran separately?

The [matched workflow study](docs/experiments.md#matched-runtime-workflows)
compares the same proposals at delegation depths 0, 1 and 3. It uses eight
fictional workflows, each with two private input variants. Each row covers
48 executions, with 18 required public messages.

| Treatment | Forbidden public deliveries | Required public messages missed | Both recipient views matched |
|---|---:|---:|---:|
| Tool rights alone | 18 | 0 | 30/48 |
| Session label | 0 | 12 | 36/48 |
| Independent jobs | 0 | 0 | 48/48 |

In a [small Qwen2.5 experiment](docs/experiments.md), the schedule reached the
public receiver **4 times out of 4** in independent jobs and **0 out of 4**
when the same job had read a private application. All four public messages
contained the approved time. The models still made errors on the private task,
so only two of the four independent workflows succeeded end to end.

The [experiment report](docs/experiments.md) includes the five simulation
baselines, receiver checks, inference costs, restart tests and a comparison
with Microsoft FIDES on 775 explicitly mapped policy inputs.

## Use the runtime

```python
import asyncio

from agent_ifc import Document, Job, JobSpec, Plan, Readers, Route, Runtime, explain


async def summarize(job: Job) -> None:
    notes = job.input("notes")
    summary = job.generate(lambda fields: fields[0].splitlines()[0], notes)
    await job.dispatch(summary)


runtime = Runtime(
    sources={
        "start": Document("review", "1", Readers.all()),
        "notes": Document("Private review\nDetails", "3", Readers.of("editor")),
    },
    routes={"news": Route(Readers.all())},
    handlers={"summarize": summarize},
)
plan = Plan((JobSpec("review", "start", ("notes",), "summarize", "news", "review"),))
result = asyncio.run(runtime.run(plan))
print(result.decisions[0].verdict)  # DENY
print(result.decisions[0].reasons)  # ('AUDIENCE_TOO_BROAD',)
print(result.receipts)  # ()
trace = explain(result, result.events[0])
print({path.source_id for path in trace.paths})  # {"notes", "start"}
```

Here the plan expected a delivery, so `result.report.ok` is false. Changing
the audience to `Readers.of("editor")` would permit this synthetic example.
Keep [explanations](docs/policy.md#explain-a-recorded-decision) restricted to
operators. Even the identity of a consulted source can be sensitive.
Use the pure [policy API](docs/policy.md) if you already have trusted evidence.

## How it works

```mermaid
flowchart TD
    Plan["Fixed plan"] --> A["Private review"]
    Plan --> B["Public release"]
    A --> C["Editor with inherited context"]
    B --> G["Dispatch gateway"]
    C --> G
    D["Provenance and current rights"] --> G
    G -->|ALLOW| R["Receiver"]
    G -->|DENY or UNKNOWN| Log["Restricted audit log"]
    Plan --> V["Reconcile obligations"]
    R --> V
```

1. **Register trusted inputs.** A versioned source has a reader set. The universal
   audience explicitly includes anonymous readers. Missing evidence stays missing.
2. **Track influence.** Each job starts with its trigger. Inputs, branch conditions,
   child activation, return values and failed calls contribute to the graph.
   Transforming text never clears its confidentiality label.
3. **Check the recipient.** A recipient needs access to every dependency at read
   time and again at delivery. An adapter must consume its one-use permission at
   the delivery boundary. A provider call is a separate disclosure.
4. **Verify effects.** Compare expected counts and routes with independent receipts.
   Inspect failures and payload mismatches separately. A timeout alone cannot
   authorize another attempt.

## What is covered

| Component | Available today |
|---|---|
| [Policy](src/agent_ifc/core/policy.py) | Immutable reader sets, closed-world authorization checks, stable reason codes |
| [Provenance](src/agent_ifc/core/provenance.py) | Append-only graph, typed edges, source-to-effect paths |
| [Runtime](src/agent_ifc/runtime.py) | Independent async jobs, scoped worker reads, per-job budgets, opaque value references |
| [Gateway](src/agent_ifc/gateway.py) | Fixed text routes, late checks, one retry after confirmed non-delivery |
| [Reconciliation](src/agent_ifc/audit.py) | Missing, unexpected, duplicate and conflicting receiver records |
| [Recovery](docs/recovery.md) | Durable job claims, pending-only resume and atomic fixed copies |
| [Adapters](docs/adapters.md) | SQLite mailbox, opt-in local Ollama and a linear LangGraph pipeline |
| [Regression suites](benchmarks/README.md) | Tournament examples and a second synthetic support domain |

## Reproduce the checks

```bash
python -m pip install -e ".[dev,langgraph]"
python -m pytest -q
python -m benchmarks.paired
python -m benchmarks.support
python -m benchmarks.workflows
python -m benchmarks.child.study
python -m benchmarks.recovery --verify
python -m benchmarks.recovery --fixed --verify
python -m benchmarks.paired --case T16 --json
python ifc_lab.py --test
python -m mypy
python -m ruff check src tests benchmarks examples
```

The [design simulator](ifc_lab.py) compares five policy and scheduling variants.
The [20 paired cases](benchmarks/paired.py) replay its expectations through the
package. The [nine support pairs](benchmarks/support.py) use separate scenarios
and expected effects. These deterministic checks test specified outcomes. They
do not establish production leakage rates or general noninterference.

Successful main-branch [CI builds](https://github.com/bissonette/agent-information-flow-control/actions/workflows/ci.yml)
provide an `agent-ifc-python` artifact with a wheel, a source distribution
and their checksums. Extract the source archive to run the examples and
benchmarks. The wheel contains the library. A separate `review-kit-ru`
artifact contains an offline form, instructions and blank answers for
[independent review](docs/child-study.md#collect-independent-reviews).

## Trust boundary

This is an experimental library for a **trusted orchestrator**. Use one runtime
per security domain. Callers must authorize source reads, assign labels, bind
actual destinations to route identities and mediate every output. Trusted Python
handlers must keep private inputs out of globals, shared caches and unregistered
I/O. The runtime cannot sandbox arbitrary code. Timing, resource contention,
provider retention and downstream redistribution are outside the model.

Read the [security model](SECURITY.md) before integrating. The original
[research design in Russian](Agent-IFC-Architecture.md) describes the longer-term
plan. The package and runnable examples define the current API.
