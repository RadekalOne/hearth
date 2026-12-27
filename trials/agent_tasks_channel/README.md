# Hearth Agent Tasks Channel (disabled offline prototype)

This directory is a standalone rehearsal. No Claude configuration, plugin, scheduled task, Matrix connection, grant, live launcher or registration is included. Ordinary server startup exits before opening a database or advertising capabilities. Only the disposable offline test client is supported. Permission flags, the hearth-test- directory prefix and the fixture client name guard against accidental startup. They provide no authentication. A different client name closes the session before the initialize response or any queue access by the client.

## Run locally

Tested on Windows with Node 26.12.1 and the existing Matrix MCP dependency @modelcontextprotocol/sdk 1.29.0. Use a local copy of that dependency, with no install or downloads. From this directory in a checkout where mcp/matrix/node_modules is populated, use the following in a disposable PowerShell session. If the dependency is in a different checkout, point NODE_PATH at that node_modules directory.

```powershell
$env:NODE_PATH = (Resolve-Path ../../mcp/matrix/node_modules).Path
node --permission --allow-fs-read=* --allow-fs-write="$env:TEMP" --allow-child-process --test --test-isolation=none channel.test.cjs
```

For Ubuntu 24.04 in WSL with Node 22.22.3, set NODE_PATH to the existing SDK dependency directory and run from this folder in a fresh network namespace. Node 22 lacks the network permission flag. The fixture checks that only loopback is present on that version.

    unshare -Urn node --permission --allow-fs-read='*' --allow-fs-write=/tmp --allow-child-process --test --experimental-test-isolation=none channel.test.cjs

The Node test harness needs subprocesses for the stdio client/server and crash tests. Node warns about that permission. The child server requires network and process spawning permissions to be absent. The negative startup test verifies that fixture mode rejects network permission on Node 26 or subprocess permission on Node 22. No child invokes a shell, vendor, model or Matrix. Only fake events and temporary databases are used.

## Boundaries

- The producer takes a synthetic joined-room Matrix sync batch. It accepts m.text messages in !agent-tasks:hearth.test from @rad:hearth.test or @codex:hearth.test with @claude:hearth.test in m.mentions.user_ids and a leading [REVIEW] tag. Plain-text mentions, edits, redacted messages and quoted-only requests do not enter the channel. Only IDs and fixed strings are emitted, never room text or HTML.
- Await consume() and its injected legacy test callback. Older server-qualified and base64 event IDs are supported outside the trial only. All rooms reserve valid event IDs in the same SQLite table before either route runs. A replay cannot change routes. A limited trial timeline skips that room and reports an incomplete batch after processing other rooms. Storage errors propagate. There is no live sync cursor or gap recovery.
- Inspect Inbox.audit() in the fixture for fixed reasons and validated event IDs. IDs outside the strict trial format appear as null. Malformed queue entries stay uncertain with invalid_queue_entry. Unrelated messages without mentions or a review tag skip the audit. Rejected reviews never fall back to the notifier. A throw, rejected promise or false result records legacy_failed. The trial holds the reservation. Outside the trial only that same room can retry a reported failure on batch replay. Successful calls and crashes with unknown outcomes stay reserved. A handler that reports failure after a side effect could repeat it outside the trial, so confirm that policy before integration. A reservation without an outcome needs inspection after a crash. The audit records attempts, so repeated rejects or gaps can appear more than once.
- The SQLite queue keeps pending events through disconnect. An exclusive lock permits one attached server per queue. Each attempt is reserved as uncertain before writing. A stream error, close or two-second send timeout during backpressure holds the row for inspection and ends the fixture session. The fixture uses asynchronous file writes on descriptor 1 so a blocked Windows pipe cannot freeze the timer. Each frame waits for drain. On a failed send the fixture records send_uncertain, closes SQLite and force-stops only its own process so a blocked OS write cannot delay normal shutdown. The two-second timer covers a notification send, excludes storage delays and cannot retract bytes. Real pipe tests stop or close the reader and check exit, audit and no resend after reopening. No automatic resend or headless fallback.
- **written means handed to the stream.** The SDK can resolve when Node accepts bytes into a buffer, even if they never reach the pipe. This state proves neither delivery nor reading or completion. The suite demonstrates this with a stream that discards every byte.
- The SDK test negotiates MCP 2025-11-25 and emits notifications/claude/channel over stdio after initialization. No tools or permission relay are advertised. Review events convey no approval. Real channel injection could consume model allowance.

## Before any live test

Obtain separate authorization. Assign a human owner for held rows, audit review and retention before enabling anything. This temporary fixture has no live monitor or automatic audit pruning. Select a trusted producer and a single opted-in interactive session. Bind exact real room, target and approved sender IDs outside this fixture. Route the original structured event before the existing notifier's command and before saving its cursor. Recover gaps, handle edits and inspect ambiguous deliveries. Do not run independent consumers for the same mention. Verify that no other watcher fires on the same event. Only fetch referenced content through already authorized tooling. Keep normal permission prompts. Verify real session registration, behavior on reconnect and allowance separately. No live behavior follows from a passing offline suite.
