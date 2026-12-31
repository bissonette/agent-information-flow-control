# Security model

Agent IFC is an experimental control for an application that owns the complete
execution path. It targets accidental or model-driven disclosures on registered
channels. Application code, source labels, access directories, plans, model
bindings and delivery adapters form the trusted computing base.

## Integration checklist

- Authenticate the caller and authorize input reads before registering documents.
  Scope each Runtime to one tenant and one security domain. The in-memory directory
  models versioned permissions. It is not an identity provider.
- Give models neither transport credentials nor direct access to a Job. Use a
  reviewed set of local transforms. Do not run model-generated Python here.
- Check every outbound channel, including intermediate model providers, tools,
  prompts, logs and errors. Disable channels that cannot be mediated.
- Keep roots independent. Use public triggers for public jobs, separate mutable
  state, budgets and caches. A job must never select or cancel a sibling based
  on a private result. The host is responsible for scheduler and resource isolation.
- Protect metadata, receipts and the result object. In-memory deliveries contain
  **actual text**. A hidden repr is not access control. Do not serialize results
  to users, telemetry or public exceptions.
- Authorize the effective audience, including future viewers where applicable.
  A point-in-time directory check cannot enforce atomic revocation on a remote
  service. Require conditional delivery or an immutable recipient set.
- Test unknown inputs, permission changes and partial failure. Treat missing
  receipts as an unresolved state. An optional [SQLite mailbox](docs/adapters.md)
  persists local effects and receipts in plaintext. Keep every file and backup
  restricted to the trusted operator. It provides no per-reader database ACL.
- Grant local worker reads explicitly at each hop. A worker can always see any
  text passed directly to it. Worker profiles limit named reads via the Job API.
  Keep grants, arguments and routing under the control of trusted handlers.
- Bound delegation and inference attempts when handlers may loop. Separate
  counters limit call counts only. Put independent jobs on separate resources
  if a blocked database, model call or scheduler can affect another observer.

## Limits

The optional [workflow journal](docs/recovery.md) is a local destination.
Protect the database, rollback journals and backups. Never use a fresh key
to retry an ambiguous operation. Restore current source rights independently
before resuming and authenticate the caller before opening the database.
Configuration fingerprints detect differences between runs. They provide
no protection against a malicious storage writer or a rolled-back backup.
The built-in fixed copy can be reevaluated before its single local commit.
An interrupted regular handler may permanently miss its delivery.

The library does not establish semantic independence, protect against hostile
host code, defend against timing channels, enforce downstream retention, or
guarantee exactly-once delivery across restarts. One event loop cannot isolate
CPU use or shared infrastructure failure. Local workers belong to the same trust
domain and cannot remove labels. External agents need a separate receiver and
a trusted provenance bridge, which is not provided here.

## Reporting

Use a private maintainer channel for sensitive reports. Do not post real
customer data, tokens, private prompts or credentials in GitHub issues.
Use synthetic examples and include the Python version and minimal steps.
