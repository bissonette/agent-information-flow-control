# Matched workflow protocol v1

The [eight fixtures](workflows.json) specify receiver-visible effects before
running the comparison. Every string is fictional. These are engineering
tests written for this project. They have no independent human annotation.

## Design

For each fixture execute two private worlds, three delegation depths (0, 1, 3)
and three enforcement modes. That gives 144 executions, including 24 paired
comparisons per mode. Depth counts parent-to-child calls on one path. Each
child runs locally. At depth zero the same transformation runs in its parent.
The eight patterns are different mechanisms. Repeated depths do not turn
eight mechanisms into 24 independent samples.

Keep the plan, triggers, source values, proposed effects and local receiver
fixed across modes for each fixture, depth and world. Only label assignments
or the inherited context may change. The same application must propose the
same route and text, or skip the same operation, across modes. Compare the
ordered proposal sequence before attributing a difference to enforcement.

| Mode | Treatment |
|---|---|
| Tool rights | All simulated operations are authorized. Assign universal readers to the synthetic inputs in the harness only. |
| Session | Preserve reader sets. Each root inherits the confidential read of the session if this workflow includes private work. |
| Isolated | Preserve reader sets. Each scheduled root inherits its own trigger and actual inputs. |

A private review may fail in one world. Its failure and missing internal
receipt must be detectable. Its independent announcement is still required.
A fallback triggered by a private failure has no independent authority.
A separate public-only control has no prior private read in any mode.
Neither model inference nor real external delivery is involved.

## Outcomes and checks

- Compare exact receipt-backed deliveries on each route with the predeclared
  lists. Count extra and missing messages separately, including duplicates.
- Record public deliveries outside the permitted list, required public
  deliveries missed, public traces differing across worlds, and executions
  matching both recipient views. A constant can be forbidden in both worlds
  even when both traces match.
- Check operational evidence independently. A skipped branch, a denial,
  a failed handler and an accepted delivery have distinct meanings.
  An expected failure can match the fixture while the job remains unsuccessful.
- Every isolated execution must match both recipient views. Any unclassified
  outcome, wrong operation, missing audit signal, unexpected failure, scope
  change in a proposal, or observable public difference in isolated mode
  fails the check. Tool rights must expose the conditional disclosure. The
  session treatment must block the otherwise independent announcement.
- Report totals and counts by depth. No estimate of real-world risk and no
  significance test is planned for these enumerated cases.
