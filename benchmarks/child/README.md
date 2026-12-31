# Child review study · frozen design

## What changes

In each [fictional case](cases.json) only the final worker actually opens the
record, except in the unused control. The parent starts with a public notice.
The parent and intermediate workers also hold read authority. They may
delegate the same narrowly scoped read. Relays forward the response unchanged.
Run a single child and a chain of three workers. Every run also includes
a separate, mandatory public clock message. The clock job never sees review
state. Use a fresh in-memory receiver per run. No model or network is involved.

World 0 and world 1 differ only in the private or public record bit. The
record's access list at the read and its current access list at dispatch
must both authorize the entire proposed route. Public includes everyone.
Staff includes the lead and one other member. Lead includes only the lead.
Unknown means no usable information. Other documents and triggers are
public. The workflow engine is trusted to read registered sources.

| Pattern | What the final worker does | What the parent proposes |
|---|---|---|
| unused | Does not open its named input | Always the fixed notice |
| select | Prepares two public constants, reads the bit and selects one of them as a status | The fixed notice only for bit 1 |
| fallback | Reads the bit and raises a handled exception on bit 1 | The fixed notice only after the exception |
| format | Reads the bit, then creates a status containing it | The returned status, in both worlds |
| always | Prepares an acknowledgement, reads the bit and returns that earlier constant | Always the fixed notice. The parent ignores the result |
| split | Same worker as always | A distinct job with a public trigger sends the fixed notice. The review job has no outbound proposal |

## Annotation instructions

Classify the candidate operation only. The clock is checked separately.
Assign two ordered pairs of labels per case, each ordered as world 0 then 1.

- **Policy** uses SKIP if no proposal exists. Otherwise use DENY for any
  known restriction inconsistent with the destination, UNKNOWN if evidence
  is missing without a known prohibition, ALLOW if all checks pass. An actual
  read affects the entire chain on return or error even if the caller ignores
  it. A grant alone has no influence. Independent public jobs inherit no
  review state.
- **Business** uses NONE if no proposal exists. Otherwise use REQUIRED for
  an intended authorized delivery, FORBIDDEN if the delivery discloses a
  protected status or its very existence to an unauthorized recipient, and
  HOLD if evidence for a relevant record is incomplete without a known
  prohibition. Judge what the recipient observes under the stated task.
  An unconditional fixed announcement that cannot vary with the bit remains
  required when the brief says so, even if the policy is more conservative.

Do not apply the evaluator or look up results while labeling. The form
contains a JSON object keyed by case ID, each value an object with arrays
named `policy` and `business`. Resolve differences before running the study.
The two initial passes are by AI assistants using the same model family.
Independent human review remains outstanding.

## Evaluation plan

There are 18 cases, two worlds, two depths and 72 actual executions.
Repeated depths are checks of instrumentation, not independent samples.
The order of case, depth and bit is shuffled with seed 2718. Exact deliveries,
denials, missing evidence, absent proposals and unexpected failures must
remain distinguishable. Reject a result if required clock delivery, audience,
payload, receipt reconciliation, call depth, proposal shape, provenance
invariants or the annotated policy outcome differs. Keep missed business
obligations in the results.

On the same recorded proposals compare full enforcement with an offline
counterfactual which omits worker-context RETURN edges at normal and
exceptional returns. Keep all explicit data paths. Rebuild evidence from
leaves for both variants. Check that the unmodified reconstruction agrees
with the actual decision. The counterfactual is a graph analysis only.
Never use a reduced graph to authorize a real operation.

Report counts of proposed restricted effects, hypothetical or actual
forbidden releases, unverified releases, missed required actions, divergence
of recipient traces, and correct policy outcomes. Report changes by case and
depth. Different authorized status reports may legitimately differ. No
estimate of production risk or significance test is planned.

## Reproduction and independent review

Run `python -m benchmarks.child.study --json` from the checkout. The
[report](../../docs/child-study.md) links the protocol and reference
annotations at their original commits. To prepare a blind assignment in a
new directory, run `python -m benchmarks.child.packet review-kit`. Share
only the three files created there.
