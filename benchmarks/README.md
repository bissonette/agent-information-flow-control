# Paired runtime checks

Install the package from the repository root with `python -m pip install -e .`.
Run the suite from the same directory so Python can import the design lab.

```bash
python -m benchmarks.paired
python -m benchmarks.paired --case T16
python -m benchmarks.paired --json
python -m benchmarks.support
```

All inputs are fictional. The JSON report includes the synthetic message bodies
the in-memory receiver accepted. No network service, model or API key is needed.

## What the checks measure

Each case builds the same plan twice in separate runtimes. Only the private
input changes. T06, T09 and T10 repeat identical inputs as controls. The
workflow calls the package API, then compares its results with the business
oracle in [ifc_lab.py](../ifc_lab.py). That file also supplies the case list
and a finite universe for comparing symbolic public audiences. The runtime
checks never invoke its simulator.

- **Delivery** checks the full ordered sequence of route, audience and text.
  Missing, duplicate or wrong messages count as mismatches.
- **Decision** distinguishes an explicit denial, incomplete evidence and a
  skipped proposal. A crash before dispatch cannot satisfy a denial check.
- **Failure** verifies the exact set of failed jobs. T16 injects a private
  failure in the second world and requires the public task to complete once
  in both worlds.
- **Audit** reconciles planned effects with receiver confirmations.
- **Pair** compares the events observable by recipients without access to the
  varied bit. An authorized private report may legitimately differ.

The command exits with status 1 if any check fails. `passing_runs` counts
individual outcomes. Check `divergent_pairs` separately to see whether a
pair of otherwise successful runs exposed different observations.

## Interpreting a result

T13 uses two predeclared routes and a private condition. T14 represents a
child's failure as a returned status. T15 models the request to a remote
provider as an outbound text delivery. T17 delegates a fixed template with
no explicit arguments after a private decision.

T19 demonstrates why matching public traces alone would be insufficient.
Sending a constant selected in a protected context can violate the policy in
both worlds even if observers see identical messages. Conversely, blocking
every message would conceal a bit while dropping required work.

These are deterministic regression examples with at most one expected delivery
per run. They cannot establish noninterference for arbitrary programs or
measure leakage rates in production. The five modes in the standalone lab
are separate simulation baselines.

## Further experiments

The [crash and recovery study](../docs/recovery.md#crash-experiment) checks
both required effects across process boundaries. Run
`python -m benchmarks.recovery --verify` for the two initial strategies and
`python -m benchmarks.recovery --fixed --verify` for the follow-up. Both
commands terminate only disposable child processes and use temporary files.

The [child-only study](../docs/child-study.md) tests whether a private read
in the last worker continues to constrain the parent after a return or error.
Run `python -m benchmarks.child.study` to reproduce its counts.

Run `python -m benchmarks.workflows` for the [matched protocol](workflow-protocol.md).
It exercises three treatments on identical proposals, including private
failures and up to three delegation steps. `--json` reports each depth and
the totals. The [fixture file](workflows.json) specifies the expected public
and internal recipient views independently of the runner.

The [experiment report](../docs/experiments.md) links the checked-in JSON
summaries and reproduction commands for the [latency benchmark](latency.py),
[FIDES policy comparison](fides.py) and [Qwen study](model_study.py).
The last two need separate optional dependencies. The local model study
commits each completed trial to [SQLite](checkpoints.py) before continuing.
