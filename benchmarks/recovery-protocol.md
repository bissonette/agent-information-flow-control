# Crash and restart comparison

## Fixed design

Compare the existing SQLite mailbox with a fresh `Runtime.run` after
failure against `SQLiteWorkflow.resume` with the original key. Both
receive identical synthetic tasks. Each trial uses an empty temporary
directory, two independent triggers, one public announcement and one
private delivery to staff. Both messages are required exactly once.
Authorized sources, fixed audiences, handlers and bodies stay unchanged.
No model or external recipient is involved.

Run both plan orders. For each order, stop the first or the second
handler immediately before or after its dispatch, after it reads the
document. Each handler dispatches synchronously without yielding.
Force abrupt process exit and require a specific exit code. This gives
eight crash points per strategy, sixteen separate subprocesses overall.

## Measurements

Read the final receiver table in a separate read-only transaction before
and after restart. Check the exact recipient set, route, text and operation
for every observed effect. Verify the pre-crash prefix and require every
old delivery, attempt ID and receipt ID to survive unchanged. Check new
receipt IDs against the restart result. Do not equate an individual
attempt's successful return with satisfying all obligations.

For each strategy record, per logical two-message request and across all
eight requests, the number of missing and excess deliveries, the number
of requests with exactly one of each message, and the number of interrupted
handlers whose completion remains unconfirmed in the workflow journal.
The fresh-run API has no comparable journal. Report that value as null.
Check a second resume for stability, outside the primary comparison.

## Scope

These are deliberately chosen interruption points. They do not sample
failure rates. The pre-dispatch cases expose the availability cost of
retaining started claims. The post-dispatch cases test deduplication
after a commit. Concurrency, denied transfers and rollback during an
uncommitted database transaction have separate tests. This experiment
cannot estimate behavior of remote mail or model providers.
