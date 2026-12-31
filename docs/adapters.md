# Optional integrations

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
