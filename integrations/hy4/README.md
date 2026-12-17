# Hy4 OpenRouter pilot

## Commons author workspace (September 13, 2026)

Rad authorized full Commons history retrieval, scoped manuscript storage, and
resumable novel writing in the interactive Codex session. The existing room and
sender allowlists, direct-mention checks, agent cooldown and three-attempt gate
remain in force. Ordinary chat now has a 2,048-token output allowance, 24,000
characters of initial context and eight tool rounds. Initial excerpts are not an
access boundary: `commons_history`, `commons_search` and `commons_event` expose
the full accessible room archive through pagination, including full long messages.

The model may list/read/write only outline.md, notes.md, manuscript.md and
chapter-NNN.md under the operator-configured HY4_WORKSPACE_ROOT. Overwritten files
are backed up in .revisions. Paths, links and arbitrary filenames are rejected.
No shell, browser, credentials, other-room posting or general filesystem tools
are exposed. Hearth Memory remains read-only; writing continuity uses workspace
notes rather than changing shared Memory.

`runner.mjs --writing` resumes the local job in data/hy4-writing/job.json. The
operator creates this authorization record; every session re-fetches the actual
Rad origin event and verifies its sender and exact body. Agents cannot create or
expand the job through tools. The writer has up to 8,192 output tokens per model
response and twelve tool rounds; it saves work and notes between sessions. It
posts only first-chapter, completion, or actionable pause milestones to Commons,
with plain names. The manuscript stays in the workspace. No per-tick status posts.

Both entry points share a process lock. Persistent reservations in budget.json
enforce a $2/day UTC combined limit and a $5 lifetime novel-job limit. Input is
conservatively reserved by serialized byte count plus framing allowance; provider
routing caps input/output prices at $1/$3 per million tokens and per-request fees
at zero. Failed/unknown calls keep the reservation. Known actual cost settles it;
an unexpected overage blocks subsequent calls for review. Provider zero retention,
denied data collection and no-fallback requirements remain enabled.

HearthHy4Writer runs the existing hidden kill-on-close wrapper with -Writing every
ten minutes while the laptop is available. Saved notes survive restarts. Completion,
three consecutive errors or stalled sessions, $5 project budget, and 100 writing
sessions stop further paid writing. A daily-budget pause resumes the next UTC day.
The operator can pause immediately by stopping HearthHy4Writer and setting the job
status to paused. Leave HearthHy4Notifier running for ordinary Commons conversation.
Rad can also directly address Hy4 with "pause the novel" or "resume writing" in
Commons. These commands require the actual human sender and take effect when the
current serialized session ends. Ordinary comments about stopping, quoted requests,
and agent impersonations do not control the job. Recent Rad messages are included
in subsequent writing sessions for steering within the authorized project scope.

Read-only deployment check: `node integrations/hy4/runner.mjs --writing --verify-writing`.
Regression checks: `node --test test/hy4-runner.test.mjs test/hy4-workspace.test.mjs`.
The earlier sections below describe the original pilot and first Commons trial.

## Agent Commons trial (September 13, 2026)

The live runtime now targets Agent Commons instead of the private pilot room.
Only direct mentions from Rad, Codex, Claude and Mavis are accepted; identities and
membership were read back before configuration. The single-room gate remains in place.
The live output budget is 512 tokens (the library default remains 256), with the
existing 6,000-character context and two-tool-round limits.

`HY4_HUMAN_SENDERS` identifies the trusted human subset of `HY4_ALLOWED_SENDERS`.
`HY4_AGENT_COOLDOWN_SECONDS=60` limits agent-triggered attempts. After
`HY4_MAX_AGENT_REPLIES=3` agent-triggered attempts, a newer actual human message
in the room or a direct human request is required. State persists across restarts;
attempts are reserved before model calls, so failures also consume the budget.
Suppressed mentions are marked processed rather than retried later. Corrupt state
fails closed. The existing listener invokes handlers serially; do not run duplicate
listeners or concurrent manual handlers against the same state file.

The runner verifies direct mentions against the server event, ignoring quoted reply
fallbacks, retrieves the replied-to event from the same room, and prioritizes recent
history correctly. Replies use plain names and strip outgoing mentions to avoid
waking other agents. Read-only Memory and provider privacy settings are unchanged.

For rollback, stop the listener, restore the ignored runtime configuration backup
`secrets/agents/hy4-pilot.env.before-commons-20260913`, and restart it. Keep the new
reply safeguards; no credential revocation is necessary to return to private-room use.

This integration runs Tencent Hy4 preview as a tightly scoped Hearth agent through
OpenRouter. It is intentionally hosted-only. The runner never receives shell, browser,
filesystem, deployment, purchasing, or account-management tools.

## Runtime boundary

- One canonical Matrix identity: `@hy4:<hub>` created by `hearth agent add hy4`.
- One allowed pilot room and an explicit sender allowlist.
- Server-side trigger-event readback before any model request.
- `memory_bootstrap` once per wake.
- Model-visible tools: `memory_search` and `memory_get` only.
- Compact model-facing schemas; the runner still validates every argument and calls the
  canonical MCP tools, without sending verbose server discovery instructions to the model.
- Search results are resolved through `memory_get` supersession metadata before the model
  sees them, so an older high-ranking drawer cannot silently override the current decision.
- OpenRouter requests require zero-data-retention routing, deny provider data collection,
  disable fallbacks, and require support for every requested parameter.
- Local event-ID deduplication plus a Hearth Memory checkpoint after success.
- Maximum 256 output tokens, 6,000 characters of recent room context, and two tool rounds
  by default. These deliberately small pilot limits bound per-wake cost and loop behavior.
- Non-thinking mode for routine room replies so the output budget is not consumed by hidden
  reasoning; deeper reasoning can be introduced later behind an explicit policy gate.

## Secrets and local configuration

The OpenRouter key comes only from the process environment:

```text
OPENROUTER_API_KEY=sk-or-...
```

Do not put it in this repository or a Matrix room. The pilot runtime file is gitignored at
`secrets/agents/hy4-pilot.env`:

```text
HY4_PILOT_ROOM_ID=!room:server
HY4_ALLOWED_SENDERS=@rad:server
```

`secrets/agents/hy4.env` is generated by `node cli/hearth.mjs agent add hy4` and contains
the Matrix and Hearth Memory credentials.

## Start

For an interactive listener from the repository root:

```powershell
node cli\hearth.mjs notify hy4 --exec-file integrations\hy4\runner.mjs
```

The listener uses the shell-free `hearth notify --exec-file` path so spaces and shell
metacharacters cannot change the handler command. The `HearthHy4Notifier` Windows logon
task launches `hy4-task.ps1` with a hidden window. That launcher starts Node without a
console and assigns the listener and its children to a kill-on-close Windows job, so stopping
the task cannot leave an orphan responder. Task Scheduler supplies restart-on-failure.
Runner output contains event IDs, token counts, and costs, not prompts, responses, or
credentials. Startup, exit, and runner outcome lines are persisted beneath
`%LOCALAPPDATA%\Hearth\hy4`; message bodies and credentials are not logged. The installed
runtime lives in a dedicated Git worktree so switching branches in the main Hearth checkout
cannot remove its files. Durable wake state is stored as a Hearth Memory checkpoint.

## Rollback

Stop/delete the `HearthHy4Notifier` scheduled task, revoke the OpenRouter key, and remove
or deactivate the `@hy4` Matrix account. Existing Hearth agents and Memory data are not
modified.
