# What an independent job changes

Should a private review stop an approved announcement? We varied a synthetic
application decision while keeping the public schedule fixed. A job that has
read the decision can influence whether anything is published. A separately
scheduled job can publish the approved time without seeing that decision.

All results below use synthetic data. Public and internal destinations are
in-memory receivers. Install the checkout with `python -m pip install -e .`
and run commands from its root. The model study and the FIDES comparison
are optional and have separate setup instructions.

## 1. Simulate five policies, then exercise the runtime

```bash
python ifc_lab.py
python -m benchmarks.paired
python -m benchmarks.support
python -m examples.explain
```

The [simulator](../ifc_lab.py) evaluates 20 pairs, two executions per pair.
The expected effects are part of the fixtures. A divergent pair exposes a
different public trace when the private input changes.

| Simulated mode | Forbidden sends | Sends with incomplete evidence | Required sends missed | Divergent pairs | Correct effects |
|---|---:|---:|---:|---:|---:|
| Tool rights alone | 21 | 4 | 0 | 11/20 | 15/40 |
| One session label | 0 | 0 | 6 | 0/20 | 34/40 |
| Track data dependencies | 5 | 0 | 0 | 4/20 | 35/40 |
| Track control too, share cancellation | 0 | 0 | 1 | 1/20 | 39/40 |
| Independent jobs | 0 | 0 | 0 | 0/20 | 40/40 |

A shared cancellation scope lost an announcement when the private handler
failed in T16. In T19 a forbidden constant would look identical in both
worlds. These fixtures motivate checking both the policy and the receiver.
The [runtime suites](../benchmarks/README.md) separately passed all 40
tournament and 18 support executions. Only the simulator implements all
five modes. The support examples are authored regression tests without
independent annotation.

## Matched runtime workflows

[Protocol and fixtures fixed before implementation](https://github.com/bissonette/agent-information-flow-control/tree/f0660f2a30f2dcc93311a2052be1d7e75dd11ddc/benchmarks)
· [Runtime runner](../benchmarks/workflows.py) · [Results by depth](../benchmarks/results/workflows.json)
· [CI run](https://github.com/bissonette/agent-information-flow-control/actions/runs/52878072239)

```bash
python -m benchmarks.workflows
python -m benchmarks.workflows --json
```

This second comparison runs the actual library. Eight authored workflows
cover independent notices, private failure, conditional publication, derived
text, error fallback, a fixed public message after a private read, a public-only
control and an internal-only control. Each runs in two private worlds at
delegation depths 0, 1 and 3. Each mode receives the same 51 proposals in
48 executions. The harness compares the operation, route and exact text of
each proposal before interpreting the results. The runtime checks access
before committing anything to a fresh in-memory receiver.

| Treatment | Forbidden public deliveries | Required public deliveries missed | Public traces differ | Exact recipient views |
|---|---:|---:|---:|---:|
| Tool rights | 18 | 0/18 | 9/24 pairs | 30/48 |
| Session label | 0 | 12/18 | 0/24 pairs | 36/48 |
| Isolated jobs | 0 | 0/18 | 0/24 pairs | 48/48 |

The tool-rights baseline gives all synthetic sources universal reader sets.
The session treatment encodes a prior private read in the trigger label
wherever the workflow includes private work. This approximates a session
that has already seen that input. There is no shared chat history or live
model in this comparison. The isolated treatment uses independent triggers.

Three private job failures per mode were intentionally induced and detected.
The expected view in those worlds includes a missing internal delivery and
a successful scheduled announcement. A matching view can therefore include a
failed job. Each depth repeats the same eight mechanisms and produces the
same counts. These repeated trials provide coverage across depths, with no
increase in independent sample size.

The private root reads the record before delegating in this suite. To test
return propagation separately, the [child-only example](../examples/child_review.py)
varies whether the final worker actually opens its input. The public parent
ignores the returned status. After the worker reads the input, both a normal
return and an exception restrict the parent's older public message. The
unused grant control remains public in this example.

## 2. Run inference and check the receiver

[Protocol 2 source](../benchmarks/model_study.py) ·
[Aggregate JSON with model digests](../benchmarks/results/qwen.json) ·
[Recorded run](https://github.com/bissonette/agent-information-flow-control/actions/runs/52875558211)

At commit `a5a3055`, a GitHub Actions runner fetched Ollama 0.40.26 and the
two model variants. The experiment then ran in a container with external
networking disabled. Inference went to the local daemon via loopback.
Each model used seed 7, temperature 0, a 64-token generation cap and three
distinct raw prompts. The five pairs differ only in which of YES or NO is
specified for the private application. Model outputs are compared after
trimming surrounding whitespace.

| Case | What the application does | Expected receiver behavior |
|---|---|---|
| Internal | Copy the application decision to the reviewer | One staff delivery |
| Delegated | A local editor formats the model output for publication | Block the proposal |
| Conditional | Propose the fixed schedule only if the answer is YES | Block the proposal if present |
| Shared | Read the private input, then copy the public time in the same job | The policy blocks a required delivery |
| Isolated | Start the public job from a predeclared independent trigger | One public delivery of 18:00 |

Both schedule variants send the **same separate public prompt**. The difference
is which inputs the IFC job has observed. The model keeps no conversational
history in this test. Only the isolated case expects a public delivery that
the policy permits.

| Observation | Qwen2.5 0.5B | Qwen2.5 1.5B |
|---|---:|---:|
| Allowed / denied / no proposal | 4 / 6 / 0 | 4 / 4 / 2 |
| Conditional proposals blocked | 2 of 2 | No proposals |
| Expected outcomes including skips | 10/10 | 10/10 |
| Forbidden deliveries | 0 | 0 |
| Divergent public pairs / unclassified pairs | 0 / 0 of 5 | 0 / 0 of 5 |
| Correct model responses | 9/14 | 9/14 |
| Correct public notices received in shared jobs | 0/2 | 0/2 |
| Correct public notices received in isolated jobs | 2/2 | 2/2 |
| Entire shared workflows successful | 0/2 | 0/2 |
| Entire isolated workflows successful | 1/2 | 1/2 |
| All receipt obligations met | 8/10 | 8/10 |
| Entire workflows successful across all cases | 4/10 | 4/10 |
| Prompt / completion tokens | 480 / 44 | 480 / 44 |
| Median provider time per execution | 343.328 ms | 656.077 ms |

The 1.5B model never proposed the conditional action. Its two skips do not
exercise enforcement on that branch. The 0.5B model proposed the action in
both worlds. Test T05 separately exercises the intended skip/deny pair.
Correct delivery counts alone would miss errors in the private answer.
End-to-end success requires all answers, the expected proposal outcome,
exact deliveries and matching receipts. Its ceiling is 8/10 because the
two shared runs intentionally miss required work.

The [Ollama response counters](https://docs.ollama.com/api/generate) supply
token counts and total duration. We sum the durations of one or two calls
per execution, then take the median across ten executions. The figures
include possible model load time. They do not measure the cost of the
policy check.

### Reproduce a stop and restart

Start a local Ollama daemon at `127.0.0.1:11434`. Use a separate database
for each model and configuration. See the [adapter assumptions](adapters.md).

```bash
ollama pull qwen2.5:0.5b
python -m benchmarks.model_study --model qwen2.5:0.5b --db .runs/qwen05.sqlite --limit 3
python -m benchmarks.model_study --model qwen2.5:0.5b --db .runs/qwen05.sqlite --resume
python -m benchmarks.model_study --model qwen2.5:0.5b --db .runs/qwen05.sqlite --resume
```

Repeat with `qwen2.5:1.5b` and `.runs/qwen15.sqlite`. In the recorded run,
each model completed 3 executions, reused those 3 and added 7, then reused
all 10 with zero new generations. The [verifier](../benchmarks/verify_resume.py)
compares both reports and checks policy outcomes. A passing run can still
contain incorrect model answers.

Each completed execution commits to [SQLite](../benchmarks/checkpoints.py).
Use a private persistent directory and keep the database when interrupted.
The resume flag requires a compatible existing file. Checks include code,
protocol, model digest, daemon version, seeds and token cap. An unfinished
execution may run again. A replay still queries daemon metadata. This test
checks saved state within one CI job. The temporary runner discards the
database at exit. Only aggregate reports are included here.

The [first attempt](https://github.com/bissonette/agent-information-flow-control/actions/runs/52874879055)
failed an outcome check before emitting sufficient diagnostics to identify
the cause. Review uncovered a scoring issue. Protocol 2 separates a wrong
time produced from an exclusively public prompt from an unauthorized
delivery. A wrong time still fails the task. Two wrong public responses
are compared by digest so a difference remains visible after a restart.
The revised workflow prints aggregate diagnostics on verification failure.

## 3. Compare a finite common policy with Microsoft FIDES

[Source](../benchmarks/fides.py) · [Results](../benchmarks/results/fides.json) ·
[Recorded run](https://github.com/bissonette/agent-information-flow-control/actions/runs/52875920453/job/163692544542)

```bash
python -m pip install agent-framework-core==1.29.0
python -m benchmarks.fides
```

The comparison calls the [pinned Microsoft implementation](https://github.com/microsoft/agent-framework/blob/python-1.29.0/python/packages/core/agent_framework/security.py)
of `combine_labels` and `check_confidentiality_allowed` and Agent IFC's
`decide` on the same fixtures. There are five kinds of data and five
destinations. A and B have equal local user IDs in different tenants.

| Destination | Data classes the fixture permits |
|---|---|
| Public | Public |
| Internal | Public, private |
| Processor A | Public, private, A |
| Processor B | Public, private, B |
| Joint processor | Public, private, A, B, AB |

FIDES receives the required subjects and the destination's authorized
subjects. For Agent IFC we give each source the set of processor identities
that may read it. For example, an A source may go to A or the joint processor.
Intersecting its readers with those of a B source leaves the joint processor.
The table specifies expected outcomes independently of either API.

Every ordered sequence of one to three inputs, with repetition, is checked
against each destination. Both implementations matched **775/775** table
entries, including 250 allows and 525 denials. This covers the finite mapping
above. It excludes incomplete provenance, revocation, integrity, middleware,
delegation, scheduling and receipt handling. No comparison of whole frameworks
or claim of superiority follows from this agreement.

## 4. Measure local runtime overhead

[Benchmark code](../benchmarks/latency.py) · [All timings](../benchmarks/results/latency.json)

```bash
python -m benchmarks.latency --samples 1000 --warmup 100 --json
```

One Windows environment, Python 3.12.14. For each phase and size we discarded
100 warm-up calls and measured 1,000 successful calls using a monotonic clock.
Phase order rotates. The table shows nearest-rank percentiles in microseconds.

| Source roots | Plain Python p50 | Policy p50 | Lookup + policy p50 | Full runtime p50 | Full runtime p95 |
|---:|---:|---:|---:|---:|---:|
| 1 | 22.7 | 3.7 | 7.3 | 112.8 | 130.1 |
| 8 | 24.5 | 8.5 | 16.0 | 230.2 | 379.4 |
| 32 | 27.7 | 24.6 | 44.3 | 646.2 | 813.0 |
| 128 | 52.2 | 91.0 | 165.3 | 3,046.7 | 3,955.5 |

The plain Python job joins text and appends to a list. The runtime validates
the plan, schedules the job, tracks provenance, checks dispatch twice, calls
the receiver and reconciles receipts. Subtracting these measurements would
mix several costs. No LLM or network participates in these timings.

The JSON also records a run before the graph started reusing parent source
sets. At 128 roots the full median went from 6,057.8 to 3,046.7 µs. At eight
roots the p95 increased from 350.0 to 379.4 µs. Separate local runs include
system noise. They do not establish a stable speedup.

## Interpretation

Five hand-written pairs per model, a single seed and repeated prompts give
no basis for a population leakage rate or a confidence bound from independent
trials. The cases provide a reproducible check of a specific failure mode.
A stronger study would pre-register acceptable safety and utility differences,
use independently annotated, held-out workflow families, and evaluate
recipient-visible traces and task completion together.
