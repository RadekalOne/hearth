# Verified HM closeout for the existing Windows runners

These integrations preserve the installed laptop tasks and their schedules. They are not a new agent service and do not grant tools, modify credentials, compact history or deploy the Memory server.

- Codex heartbeat uses replaceable checkpoints instead of quiet-hour diaries, reads current relay tools, and saves/reads back evidenced material outcomes.
- Reflection explicitly includes diaries when searching history, uses coverage watermarks, preserves uncertain corrections for review, and verifies saved records.
- The shared helper checks authenticated identity, retries reads and idempotent checkpoint replacements, rejects MCP tool errors, and verifies exact readback.
- Codex and reflection runners require a fresh checkpoint containing their unique run ID. A model process returning zero is insufficient. A separate runner receipt distinguishes verified closeout from truth/completeness of project claims.
- Reflection's launcher waits for the real process and returns its exit code. The former asynchronous launcher could report success before reflection finished.
- Mavis's existing heartbeat checkpoint now retries, verifies readback and fails the task if persistence cannot be confirmed.

The scripts match an installation at `%USERPROFILE%\AI Projects`. Put the helper beside the runner scripts. Reflection takes `-ProjectRoot`; adjust the other existing installation paths and VBS launcher for a different layout. Preserve existing per-agent credentials and tool grants.

Before installing, back up the existing files and check that the corresponding tasks are not running. Copy the scripts into that installation, preserving schedules. Restore the backed-up files to roll back. The old reflection CMD file can remain as unused recovery material.

Run `powershell -NoProfile -File test/hm-runner.test.ps1` for isolated failure-path tests. Codex and reflection accept `-VerifyOnly` for a live unattended probe: this only writes/readbacks their dedicated `hm-closeout-probe` checkpoints and receipts, with no room activity or project work.

Memory 0.8.4 supports optional persistent idempotency keys. Verify the capability through bootstrap before using it. Save-HearthOutcomeVerified requires a stable logical-outcome key and verifies identity, content and source on readback. Identical retries reuse the same key and payload; a changed payload is rejected. Derive keys from the originating event/task plus outcome index, never the changing runner run ID. Without this capability, reconcile uncertain appends by search/readback before retrying. Checkpoint replacements can safely retry the same payload.

For desktop installation, follow DESKTOP-HANDOFF.md at the package root. These are laptop reference scripts: adapt paths, credentials lookup, signatures and every checkpoint surface consistently before enabling them on another machine. Do not overwrite laptop checkpoints or create duplicate global reflection/maintenance jobs.

These runners cover their own sessions. Arbitrary interactive sessions in other apps need their own completion integration. The companion Codex heartbeat automation can recover supported outcomes from completed Codex tasks and verify these runner receipts. Mention-only model pilots retain their existing read-only/write restrictions; silence is not evidence of failure. Remote desktop rollout and semantic verification of every historical claim remain separate work.
