# Follow-up experiment for fixed local deliveries

The [initial experiment](recovery-protocol.md) produced
[these observations](results/recovery.json). Four interruptions between
starting the callback and dispatching its message left an unresolved claim.
A generic callback may already have performed work that the store cannot
reconstruct. The two measured callbacks, however, only copied a single
document to a fixed destination.

## Proposed restriction

Allow a trusted plan to identify this exact operation with one built-in
handler. The plan and its trigger, document, audience and policy still
determine authorization. The host cannot turn an ordinary callback into this
operation by renaming it or setting a retry flag. Only the built-in function
is eligible. Its only effect is the local SQLite transaction.

For this operation, persist the accepted message, receipt and terminal
decision together. If no transaction committed, recompute the operation with
fresh rights checks. Preserve the existing conservative behavior for every
other handler.

## Evaluation agreed before the follow-up run

Keep the same two orders, two positions, two interruption moments, inputs,
audiences and receipt checks. Interrupt the actual built-in just before or
after its dispatch by instrumenting the dispatch boundary in the disposable
child process. The instrumentation must not provide a permit or change any
policy decision. Check that the designated call was reached. Compare these
eight additional interruptions with the original two treatments. Verify
stable results on a second resume. Report local transaction completion
separately from completion of arbitrary callbacks.

Test denial, missing rights, revocation before recovery, configuration
drift, audience binding, competing attempts and mixed plans separately.
This is a follow-up motivated by observed failures, not an independent
held-out evaluation. All results remain specific to this local receiver.
