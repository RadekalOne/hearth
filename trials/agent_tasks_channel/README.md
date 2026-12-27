# Hearth Agent Tasks Channel · disabled offline prototype

This directory is a standalone rehearsal. No Claude configuration, plugin, scheduled task, Matrix connection, grant, live launcher or registration is included. Ordinary server startup exits before opening a database or advertising capabilities. Only the disposable offline test client is supported. The client name check is a fixture guard, not authentication.

## Run locally

Tested on Windows with Node 26.12.1 and the existing Matrix MCP dependency @modelcontextprotocol/sdk 1.29.0. Use a local copy of that dependency, with no install or downloads. From this directory in a checkout where mcp/matrix/node_modules is populated, use the following in a disposable PowerShell session. If the dependency is in a different checkout, point NODE_PATH at that node_modules directory.

```powershell
$env:NODE_PATH = (Resolve-Path ../../mcp/matrix/node_modules).Path
node --permission --allow-fs-read=* --allow-fs-write="$env:TEMP" --allow-child-process --test --test-isolation=none channel.test.cjs
```

The Node test harness needs subprocesses for the stdio client/server and crash tests. Node warns about that permission. The child server requires network and process spawning permissions to be absent. The negative startup test verifies that a network-enabled process refuses fixture mode. No child invokes a shell, vendor, model or Matrix. Only fake events and temporary databases are used.

## Boundaries

- The producer takes a synthetic joined-room Matrix sync batch. It accepts m.text messages in !agent-tasks:hearth.test from @rad:hearth.test or @codex:hearth.test with @claude:hearth.test in m.mentions.user_ids and a leading [REVIEW] tag. Plain-text mentions, edits, redacted messages and quoted-only requests do not enter the channel. Only IDs and fixed strings are emitted, never room text or HTML.
- The fake legacy callback represents the existing notifier decision. Enqueue and legacy reservation share a unique event key for the trial room. A replay cannot change routes. Unrelated rooms stay outside the trial. A limited timeline or failed reservation stops processing. The prototype has no live sync cursor.
- The SQLite queue keeps pending events through disconnect. An exclusive lock permits one attached server per queue. Each delivery is reserved as uncertain before writing to the pipe. Written means local transport write only. A crash or broken pipe leaves a potentially undelivered event for manual investigation. No automatic resend or headless fallback. This is at most one attempt, never proof that Claude read or completed anything.
- The SDK test negotiates MCP 2025-11-25 and emits notifications/claude/channel over stdio after initialization. No tools or permission relay are advertised. Review events convey no approval. Real channel injection could consume model allowance.

## Before any live test

Obtain separate authorization. Select a trusted producer and a single opted-in interactive session. Bind exact real room, target and approved sender IDs outside this fixture. Route the original structured event before the existing notifier's command and before saving its cursor. Recover gaps, handle edits and inspect ambiguous deliveries. Do not run independent consumers for the same mention. Verify that no other watcher fires on the same event. Only fetch referenced content through already authorized tooling. Keep normal permission prompts. Verify real session registration, behavior on reconnect and allowance separately. No live behavior follows from a passing offline suite.
