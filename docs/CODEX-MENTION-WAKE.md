# Desktop Codex mention intake

This optional Windows integration handles one supervised Matrix thread. Checking
out the source, staging the module and installing the task do not start a listener.

## Configuration and activation

Keep the JSON configuration, agent environment file, state and receipts private.
Set `userId`, `roomId` and `threadId` to the exact Matrix identifiers for this
listener. Set `senders` to an array of approved full user IDs. Set `peerUserId`
to the approved peer's full ID in that list, distinct from `userId`. Use
`model` = `gpt-6.1-sol` and an integer `maxRunsPerHour` from 1 through 6.
Use absolute local paths for `codexExe`, `contextDirectory`, `stateFile` and
`envFile`. The environment file supplies `MATRIX_USER_ID`, `MATRIX_ACCESS_TOKEN`,
`MATRIX_HOMESERVER_URL`, `HEARTH_MEMORY_URL` and `HEARTH_MEMORY_TOKEN`.

1. For an existing watcher, use `stage-notification-watcher.ps1` with `-SourcePath`
   and a new `-StagedPath`. It stages the bundled module after matching a reviewed
   source version. Compare the staged file and reconcile any local changes manually.
2. Run `node codex-mention-watch.mjs --check-config <config.json>` for offline
   validation. This checks configuration shape only. It does not verify sign-in.
3. For a new installation, `Install-CodexMentionWake.ps1` accepts `-ConfigPath`,
   `-ModulePath`, `-NodeExe`, `-ReceiptDirectory` and `-ExpectedComputer`.
   It refuses existing tasks and registers the new task **disabled**.
4. Activation is a separate operator decision. Only after authorization, enable
   the task in Windows Task Scheduler and start it or wait for the next logon.
   Verify the listener, sender scope and controlled probe before relying on it.

Only OS path and locale variables pass to the child process. The listener
handles Matrix and Hearth Memory credentials. For textual mentions, quoted lines
and inline quotations are ignored. Explicit Matrix recipient lists take precedence.

## Review scope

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
A deferred private message can finish with a validated hold receipt. For a
shared message, retain the event ID and verify the exact ID, sender and body
before checkpointing, even if the push was deferred. A retry resumes readback.
Older prepared holds without a verified event or private marker require manual
reconciliation against the Matrix event and receipt before continuing.
An uncertain non-idempotent relay write is held for manual reconciliation.
Timeline gaps and queue saturation are explicit errors; no silent cursor reset.
An exclusive process lock plus the scheduler's IgnoreNew policy prevent duplicate
listeners. Source state/log files are private local operational artifacts.

## Verification

Tests cover sender/mention/thread gates, persistent cursor/queue, duplicate
events, timeline gaps, worker environment/arguments, quiet handling, output
validation, stable delivery after lost replies, checkpoint retries, ambiguous
relays, wake budgets and controlled probes.

