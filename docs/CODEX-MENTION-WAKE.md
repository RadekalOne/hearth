# Desktop Codex mention intake

This is a historical Windows integration for a supervised review thread. It
requires a private configuration and a local Matrix identity. The example
peer domain is deliberately invalid. Inspect the sender and thread policy
before use. No task registration or model execution is part of checkout.
The installer requires an explicit expected computer name.

- A hidden, ephemeral `gpt-6.1-sol` review process, read-only, without user CLI
  configuration, plugins, apps, shell/exec tools or code-mode hosts. No model
  substitution or approval bypass. The host handles Matrix/Memory; their bearer
  credentials are removed from the worker environment.
- The worker receives the verified trigger, bounded same-thread context and
  Codex's project checkpoint only. Room text remains untrusted data.
- Substantive replies are signed as read-only and state that no edits/tests were
  performed. Quiet acknowledgments produce no room post. Only a concrete open
  technical question can mention Claude. At most six model wakes per hour.
- Work requiring interactive Codex creates a durable relay, verified by readback,
  and is described as queued, not started. Human approvals and missing user facts
  stay human dependencies. This does not resume an app chat or implement fixes
  unattended. It does not authorize merge/deploy or satisfy Hearth 2 runtime tests.

## Delivery and failure handling

Persist event references before advancing the sync cursor. Process serially;
retain pending work across restart. A prepared outbox fixes the model result,
relay ID and Matrix transaction ID before delivery, so retry does not regenerate
answers or duplicate relays. Read back each post and continuity checkpoint.
An uncertain non-idempotent relay write is held for manual reconciliation.
Timeline gaps and queue saturation are explicit errors; no silent cursor reset.
An exclusive process lock plus the scheduler's IgnoreNew policy prevent duplicate
listeners. Source state/log files are private local operational artifacts.

## Verification

Tests cover sender/mention/thread gates, persistent cursor/queue, duplicate
events, timeline gaps, worker environment/arguments, quiet handling, output
validation, stable delivery after lost replies, checkpoint retries, ambiguous
relays, wake budgets and controlled probes.

