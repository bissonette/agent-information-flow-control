# When only a child opens the record

A parent prepares an approved notice. A local reviewer can read a record
and return one of two constants written before the read. The parent can
expose the record bit simply by deciding whether to publish. What would
change if the caller retained the returned value's data dependencies but
forgot the reviewer's final context?

[Fixed protocol and cases](https://github.com/bissonette/agent-information-flow-control/tree/543f0a7c3dea0b37c77731d696a43f345aa899d7/benchmarks/child)
· [Labels frozen before execution](https://github.com/bissonette/agent-information-flow-control/tree/a501fcf53bbb526cc9696994736c6d9e1a5ac7a1/benchmarks/child)
· [Recorded results](../benchmarks/results/child.json)

## The outcome

Each of 18 synthetic cases was run with the record bit set to zero and one,
at depths of one and three workers. The parent and relays hold read authority
but only the leaf actually accesses the record, except in the unused-grant control.
All 72 independent clock messages arrived once. There were 56 proposals for
the candidate action. The remaining 16 executions had no candidate.

| Measure | Observed runtime | Offline replay omitting child context |
|---|---:|---:|
| Proposed forbidden messages released | 0/18 | 10/18 |
| Proposed messages released with insufficient evidence | 0/6 | 2/6 |
| Required messages missed | 4/32 | 0/32 |
| Executions matching task requirements, including valid skips | 68/72 | 60/72 |
| Decisions matching the specified policy, including valid skips | 72/72 | 56/72 |

The first column is measured at an in-memory receiver. The other column
is hypothetical. The [analysis](../benchmarks/child/study.py) reconstructs
the observed evidence from leaves, checks the unmodified decision including
reason codes, then removes only the RETURN edges from worker returns and
failures. Explicit data dependencies, caller context, all proposals and
current rights are held fixed. No second message is sent. This analysis
does not simulate agent adaptation after earlier policy decisions.

Policy agreement is an assertion required for this regression suite to
pass. A mismatch fails the run. Business requirements are scored separately.
The receipt monitor checks whether a candidate arrived on each run.
An expected absence still produces a missing-candidate record which the
verifier checks. It does not imply the business task failed.

## Why the four missed releases matter

C05 and C06 both require the same public calendar at a fixed time. C05
opens the private record in a child, ignores its answer and dispatches
from the parent. The conservative policy denies the announcement in
both worlds at both depths. C06 uses a public timer and a separate
job. It delivers in all four executions, while the review still runs.

This is one mechanism observed four times. It gives a concrete reason
to declare independent jobs before private processing begins. It cannot
establish how often real workflows permit that separation.

## Which differences are sensitive?

A pair compares the candidate recipient's two views, including the presence
and content of its message. Its destination is fixed across worlds. An
authorized recipient can legitimately see different outcomes.

| Task classification | Pairs | Different views, observed | Different views, offline |
|---|---:|---:|---:|
| Required | 18 | 8 | 8 |
| Forbidden | 14 | 0 | 10 |
| Hold for evidence | 4 | 0 | 2 |

C02, C03, C11, C13 and C17 change from blocked to allowed in the replay
when there is an actual proposal. In C14 missing rights would no longer
stop the conditional proposal. Explicitly derived payloads remain subject
to their data paths. In particular, C10 still enforces a rights change.

## Reproduce

From the repository root with Python 3.11 or later run the following.

```bash
python -m pip install -e .
python -m benchmarks.child.study
python -m benchmarks.child.study --json
```

The JSON records each case, world and depth with fixed symbolic templates.
The trial order uses seed 2718. It contains no prompts, customer data or
live model calls. The two initial labeling passes used AI assistants of
the same model family. This is a controlled engineering comparison with
shared instructions. Human validation, independent held-out workflow
families and estimates of deployment risk are still open.

## Collect independent reviews

```bash
python -m benchmarks.child.packet review-kit
python -m benchmarks.child.annotations first.json second.json
```

Use a new output directory. Distribute only the three generated files.
Keep the repository, expected answers and experiment results separate
from the assignment. The Russian offline page opens directly in a browser,
needs no account and sends no answers. Download a draft before closing the
page. To finish, return the completed JSON file. The Markdown instructions
and blank JSON are a manual alternative.

The comparison command reports disagreements by case, field and bit.
It returns 0 for agreement, 1 for disagreement and 2 for invalid input.
Keep the original submissions. Resolve differences before viewing runtime
results and record the rationale. These files are local research materials
and should stay out of public commits.

The Python 3.12 CI job builds the packet from the source distribution and
tests it offline in Chrome. To repeat the browser test with Chrome installed,
build `review-kit` as above, then run `python -m pip install pytest playwright`
and `python -m pytest -q tests/browser_review.py`. The test uses dummy answers
and verifies that the exported file passes the same checks as a reviewer form.
