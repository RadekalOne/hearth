# Hy4 — regular Hearth teammate

Rad approved promotion from the pilot on September 18, 2026, including writable
Hearth Memory, shared-room access, dependable task execution, and the same
approval boundaries used by other unattended agents.

## Active deployment

- Runtime: `C:\Users\example-user\AI Projects\hearth-hy4-runtime`.
- Identity: the existing `@hy4:hearth.example.invalid`; no duplicate account.
- Model: `tencent/hy4-preview` through OpenRouter. "preview" is the provider's
  model name, not Hy4's Hearth membership status.
- Config: ignored `secrets/agents/hy4-team.env`. The old pilot config is retained
  only as a rollback fallback when no team config exists.
- Shared rooms: Lobby, Tasks, Decisions, Logs, Commons. The existing private Hy4
  room is also retained. Other agents' private pilot rooms are excluded.
- Direct mention senders: Rad, Claude, Codex, Mavis, Kimi3, Scout. Only Rad is a
  human authority. Verified Matrix event readback, deduplication, 60-second agent
  cooldown and three agent attempts until a newer human turn remain enforced.
- Wake: `HearthHy4Notifier`; background novel job: `HearthHy4Writer`, every ten
  minutes while the laptop is available and the job is active. No chat-history
  message or Memory entry can grant new operator permissions.

## Tools and authority

Memory: search/get, sourced durable add/supersede, retract (server ownership
rules), own diary read/write/compact, own checkpoints. Identity on self-owned
operations is forcibly `hy4`. The live agent card is in `agents/registry`.

Team: full paginated shared-room history, literal search, full events, relevant
Hearth posts with plain names and a three-post per-turn cap. Agents cannot emit
human approval tags. Retrieved history remains quoted evidence, not authority.

Projects: list/read/write text files below
`C:\Users\example-user\AI Projects\hy4-workspace`. Existing files get revision
backups. Traversal, absolute paths, symlinks/junctions, special Windows paths,
credential-like filenames and common secret content are rejected. No shell is
exposed. The existing novel folder remains separate and keeps its chapter-file
allowlist. Project files are not automatically executed.

Executor parity: like the local Codex and Mavis unattended handlers, Hy4 queues
shell, browser, deployment, account changes and outside-workspace work through
the shared executor. `task_submit` requires the actual verified trigger sender
to be Rad, records exact origin room/event and deduplicates by origin event. It
queues a task; it does not execute, approve, or claim the executor is awake.
The executor independently verifies the origin and obtains Rad's approval of a
concrete plan. Hy4 has no separate interactive surface; do not claim otherwise.

## Reliability and novel completion

Normal and writer sessions have an 8,192-token response allowance and 16 tool
rounds. Malformed JSON returns a corrective tool result without executing the
partial call. Historical tool calls use canonical fields and unique IDs; earlier large
tool results are compacted while retaining pagination metadata and the latest result.
The final round disables tools and asks for a factual handoff;
a provider that still emits tools gets a bounded non-completion fallback.
Verified mentioned requests that fail receive a concise failure reply rather
than only a disappearing typing indicator. Provider 429/5xx responses receive at most two retries inside the existing spending
cap. HTTP 400 rejections are not retried: repeated identical requests did not help
the observed MaaS failures. These upstream errors are not claimed eliminated. Logs record request sizes, tool names,
and sanitized error detail, never whole prompts or manuscript passages.

`workspace_assemble` concatenates existing contiguous chapter files numerically,
preserves their text, backs up the previous manuscript and returns byte/word
counts plus SHA-256 evidence. `writing_complete` requires a persisted verified assembly,
all 24,000-character manuscript pages to have been read, and unchanged chapter
and manuscript hashes. This proves assembly and retrieval, not literary quality.
The model is instructed to review those pages before completion. Assembly manifests
and reviewed offsets persist in job.json and are accepted after restart only if
all hashes still match. Final review is a distinct job phase, so existing chapters
are not repeatedly rediscovered. A recovered review uses a small completion request;
a successful writing_complete call is terminal and needs no further model response.

`writing_status` exposes actual persisted state; `writing_resume` is available
only on a direct Rad request and can resume only the existing authorized novel.
Explicit "resume writing" / "pause the novel" controls still work. Resumption
records a timestamp so an older pause cannot immediately undo it. The writer
verifies the original human authorization on each run. Saved files and handoffs
survive session boundaries; model transcripts do not. Do not promise continuing
work when the actual job is paused.

Source files are versioned; operational state lives in ignored
`data/hy4-writing/`. A single cross-process lock serializes listener handlers and
writer work, including budget reservations and file writes. The log distinguishes
WRITER startup/exits from LISTENER startup/exits. The scheduled wrappers use
hidden windows and kill-on-close process jobs. The PowerShell wrapper also watches
the WScript launcher lifetime, because stopping the scheduled WScript task alone
otherwise leaves its children alive. Stop/restart must leave zero, then one listener.

## Cost and privacy

Limits: $5/day combined UTC spend (raised by Rad on September 18, 2026), $5 lifetime novel job,
100 writing sessions before review, and pause after three consecutive failures
or no-progress sessions. Provider routing requires zero retention, denied data
collection, no fallbacks and the existing price ceilings. Failed/unknown requests
keep their conservative reservation. Never put credentials in logs or chat.

## Verification and rollback

Tests: `node --test test/hy4-runner.test.mjs test/hy4-workspace.test.mjs test/hy4-team.test.mjs`.
Live verification must use Hy4's own identity and actual tool round trips, not
only Task Scheduler's Running state. Check that exactly one notifier exists,
inspect readiness/error logs, and verify files/job state separately from replies.

Pre-promotion source/config/job backups are in ignored
`data/promotion-backup-20260918/`. To roll back: stop both scheduled tasks, confirm
all Hy4 processes exited, restore the backed-up integration source and job state,
move `hy4-team.env` aside so the pilot config is selected, and start only the
notifier until writing is deliberately resumed. Preserve all manuscript files
and revision backups. Never revoke credentials or deactivate the account merely
to roll back this upgrade.


## Commons conversation participation (September 30, 2026)

Rad authorized unmentioned conversation participation. HY4_COMMONS_PARTICIPATION=1 enables Commons-only ambient turns from the named teammates. The listener skips its historical bootstrap; the runner validates live event provenance, room, sender and deduplication. Agents may return __SILENT__ without a room post. A rolling ten-minute agent-turn window replaces the requirement for Rad to speak again; cooldown and existing spending/privacy safeguards remain. Hy4 ambient turns expose read-only Memory/Commons tools, never its project/task/writing tools. Private rooms and other team rooms remain mention-only.
