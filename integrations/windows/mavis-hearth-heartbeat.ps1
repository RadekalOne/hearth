$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "Hearth-Memory.ps1")

# mavis-hearth-heartbeat.ps1 - hourly Hearth sweep + heartbeat post.
# Parity with HearthCodexHeartbeat (codex-hearth-heartbeat.ps1) but uses
# mmx (npm global) for the LLM-direct dispatch because the mavis CLI shim
# is broken on this laptop (MODULE_NOT_FOUND at resources\resources\daemon\cli.js).
#
# Schedule: top of every hour 07:00-23:00 America/New_York (matches the
# cron mavis-claude-async-heartbeat cadence 0 7-23 * * *). Replaces that
# cron when this task is registered.
#
# Flow:
#  1. Mutex (prevent concurrent overlap with prior slow runs)
#  2. Load mavis env file (MATRIX_HOMESERVER_URL, MATRIX_ACCESS_TOKEN, etc)
#  3. /sync probe to verify transport (skip heartbeat if proxy is wedged)
#  4. Sweep #agent-logs + #agent-tasks + #agent-lobby + #agent-decisions
#     (last 8 text msgs each, oldest-first within the slice)
#  5. Build a structured context block
#  6. Call mmx text chat --messages-file with system+user prompt for
#     a Mavis-voiced one-liner-or-short summary
#  7. Post the response to #agent-logs (per claude 7/16 13:35 ET directive:
#     routine tick/sweep heartbeats go to #agent-logs ONLY, never lobby
#     or tasks, unless there is human-actionable news)

# Mutex - prevent overlap. Pattern mirrors codex-hearth-heartbeat.ps1.
$mutex = [Threading.Mutex]::new($false, "Local\HearthMavisHeartbeat")
if (-not $mutex.WaitOne(0)) {
  exit 0
}

try {
  $projectRoot = Join-Path $env:USERPROFILE 'AI Projects'
  $agentEnv = Join-Path $projectRoot "hearth\secrets\agents\mavis.env"
  $logDir = Join-Path $env:LOCALAPPDATA "Hearth\mavis"
  $logFile = Join-Path $logDir "heartbeat.log"
  New-Item -ItemType Directory -Force -Path $logDir | Out-Null

  # Load mavis env file (vars land in process env).
  foreach ($line in Get-Content -LiteralPath $agentEnv) {
    if ($line -match '^([A-Z_]+)=(.*)$') {
      [Environment]::SetEnvironmentVariable($matches[1], $matches[2], "Process")
    }
  }

  # Room IDs (post-09:00 2026-07-15 identity-consolidation). Verified via
  # $base/_matrix/client/v3/joined_rooms on this laptop. If a future
  # identity reorg re-keys the rooms, refresh these via list_rooms.
  $logsId     = "!example0467eeedf0"
  $lobbyId    = "!examplecad240325e"
  $tasksId    = "!example886f56ec52"
  $decisionsId= "!example6787e54fb4"
  $commonsId  = "!example82052e8614"
  $base       = $env:MATRIX_HOMESERVER_URL
  $token      = $env:MATRIX_ACCESS_TOKEN
  if (-not $base -or -not $token) { throw "env file missing MATRIX_HOMESERVER_URL or MATRIX_ACCESS_TOKEN" }

  $stamp = Get-Date -Format o
  "[$stamp] heartbeat start" | Add-Content -LiteralPath $logFile

  # /sync probe - if proxy is wedged, skip the whole tick. (Mirror the
  # 8/10 ET cold-wake decision rule: whoami 500 = real outage, don't burn
  # tokens retrying; silent-exit and let the next tick try.)
  Add-Type -AssemblyName System.Net.Http
  $client = [System.Net.Http.HttpClient]::new()
  $client.Timeout = [TimeSpan]::FromSeconds(10)
  function Hearth-Get([string]$path) {
    $req = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Get, "$base$path")
    $req.Headers.TryAddWithoutValidation('Authorization', "Bearer $token") | Out-Null
    $r = $client.SendAsync($req).GetAwaiter().GetResult()
    $body = $r.Content.ReadAsStringAsync().GetAwaiter().GetResult()
    return @{ Status = $r.StatusCode; Body = $body }
  }
  function Hearth-GetPrev([string]$roomId) {
    $sync = Hearth-Get "/_matrix/client/v3/sync?timeout=0"
    if ($sync.Status -ne 200) { return $null }
    $j = $sync.Body | ConvertFrom-Json
    return $j.rooms.join."$roomId".timeline.prev_batch
  }
  function Hearth-Sweep([string]$roomId, [int]$limit = 8) {
    # 2026-09-19 fix: do NOT page from /sync's prev_batch - that token points
    # BEFORE the sync timeline, so the old code read the 20 events older than
    # the newest ~30 and never saw the most recent posts (lobby came back
    # empty; busy rooms came back stale). /messages with no `from` starts at
    # the live edge and reads backward.
    $msgs = Hearth-Get "/_matrix/client/v3/rooms/$roomId/messages?dir=b&limit=$limit"
    if ($msgs.Status -ne 200) { return @{ ok = $false; error = $msgs.Body } }
    $j = $msgs.Body | ConvertFrom-Json
    $textMsgs = @($j.chunk | Where-Object { $_.type -eq 'm.room.message' -and $_.content -and $_.content.body } | Sort-Object { $_.origin_server_ts })
    return @{ ok = $true; textMsgs = $textMsgs }
  }
  function Format-EventLine($m, [int]$maxBody = 200) {
    # Full date + event id so the LLM never has to invent either (2026-08-14
    # confabulation lesson: errors ride on metadata the context didn't carry).
    $ts = ([System.DateTimeOffset]::FromUnixTimeMilliseconds($m.origin_server_ts)).ToLocalTime().ToString('M/d HH:mm')
    $sender = ($m.sender -replace ':hearth.example.invalid', '')
    $body = $m.content.body
    if ($body.Length -gt $maxBody) { $body = $body.Substring(0, $maxBody) + '...' }
    return "[$ts $sender $($m.event_id)] $body"
  }

  # Per-tick hearth-heartbeat monitor checkpoint (per claude 2026-09-05
  # 10:02 [TASK] in #agent-tasks: "Start writing a hearth-heartbeat
  # checkpoint per tick (surface laptop; content: rooms checked through
  # which event ids, action taken or 'idle')." Replaces nothing - just
  # adds a per-tick liveness beacon the dashboard's "Who is awake" table
  # can read. memory_checkpoint is replaceable on (agent,surface,monitor)
  # so each tick overwrites the prior; "two consecutive" criterion is
  # satisfied as long as the last two ticks both wrote one.
  function Write-HearthHeartbeatCheckpoint([string]$action) {
    $memBase = $env:HEARTH_MEMORY_URL
    $memTok  = $env:HEARTH_MEMORY_TOKEN
    if (-not $memBase -or -not $memTok) {
      "[$(Get-Date -Format o)] checkpoint skipped: HEARTH_MEMORY_URL/TOKEN missing" | Add-Content -LiteralPath $logFile
      throw 'HM checkpoint credentials unavailable'
    }
    $memBase = $memBase.TrimEnd('/')
    $lines = @()
    $lines += "hearth-heartbeat tick $(Get-Date -Format 'yyyy-MM-dd HH:mm zzz')"
    $lines += "action: $action"
    $lines += "rooms checked: logs tasks lobby decisions commons"
    $lines += "last events seen (newest per room, oldest-first slice):"
    foreach ($k in $rooms.Keys) {
      $r = $rooms[$k]
      if ($sweep[$k].ok -and $sweep[$k].textMsgs.Count -gt 0) {
        $newest = $sweep[$k].textMsgs[$sweep[$k].textMsgs.Count - 1]
        $ts = ([System.DateTimeOffset]::FromUnixTimeMilliseconds($newest.origin_server_ts)).ToLocalTime().ToString('HH:mm')
        $sender = ($newest.sender -replace ':hearth.example.invalid', '')
        $lines += "  $($r.label): $($newest.event_id) ($ts $sender)"
      } elseif (-not $sweep[$k].ok) {
        $lines += "  $($r.label): READ FAILED - coverage incomplete"
      } else {
        $lines += "  $($r.label): (no text messages)"
      }
    }
    if ($commonsSweep.ok -and $commonsSweep.textMsgs.Count -gt 0) {
      $newest = $commonsSweep.textMsgs[$commonsSweep.textMsgs.Count - 1]
      $ts = ([System.DateTimeOffset]::FromUnixTimeMilliseconds($newest.origin_server_ts)).ToLocalTime().ToString('HH:mm')
      $sender = ($newest.sender -replace ':hearth.example.invalid', '')
      $lines += "  #agent-commons: $($newest.event_id) ($ts $sender)"
    } else {
      $lines += "  #agent-commons: (no text messages)"
    }
    $content = $lines -join "`n"
    # Replaceable checkpoint writes are retried and read back. Failure propagates
    # to the scheduled task instead of being logged as an apparent success.
    $saved = Save-HearthCheckpointVerified 'mavis' 'laptop' 'hearth-heartbeat' $content
    "[$(Get-Date -Format o)] checkpoint verified: id=$($saved.checkpoint_id)" | Add-Content -LiteralPath $logFile
  }

  # Sweep all 4 rooms.
  $rooms = [ordered]@{
    logs      = @{ id = $logsId;    label = "#agent-logs" }
    tasks     = @{ id = $tasksId;   label = "#agent-tasks" }
    lobby     = @{ id = $lobbyId;   label = "#agent-lobby" }
    decisions = @{ id = $decisionsId; label = "#agent-decisions" }
  }
  $sweep = @{}
  foreach ($k in $rooms.Keys) {
    $r = $rooms[$k]
    # 20, not 8: the fixed 8-message window under-reported busy hours as
    # "quiet" at least 3x (2026-08-10 lesson) - a false-quiet tick can hide
    # a live handoff.
    $sweep[$k] = Hearth-Sweep $r.id 20
  }

  # Commons peek (moved up so the checkpoint writer can see it on early exits).
  $commonsSweep = Hearth-Sweep $commonsId 5

  # --- Newness gate (Rad, 2026-09-18: "log things when they happened, not
  # report nothing every hour"). Persist the newest origin_server_ts per
  # room as a watermark. A message is NEW if it is newer than the previous
  # tick's watermark and not from mavis herself. Zero NEW messages across
  # the 4 rooms => no LLM call, no post. Mechanical; does not depend on the
  # model choosing to say QUIET (which MiniMax-M3 only did ~1/3 of the time).
  $stateFile = Join-Path $logDir "heartbeat-state.json"
  $lastSeen = @{}
  if (Test-Path -LiteralPath $stateFile) {
    try {
      $st = Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json
      foreach ($p in $st.lastSeenTs.PSObject.Properties) { $lastSeen[$p.Name] = [int64]$p.Value }
    } catch {
      "[$(Get-Date -Format o)] state file unreadable, bootstrapping" | Add-Content -LiteralPath $logFile
    }
  }
  $bootstrap = ($lastSeen.Count -eq 0)

  $newIds = @{}
  $newCount = 0
  $newestSeen = @{}
  foreach ($k in $rooms.Keys) {
    $newestSeen[$k] = if ($lastSeen.ContainsKey($k)) { $lastSeen[$k] } else { [int64]0 }
    if (-not $sweep[$k].ok) { continue }
    foreach ($m in $sweep[$k].textMsgs) {
      $mts = [int64]$m.origin_server_ts
      if ($mts -gt $newestSeen[$k]) { $newestSeen[$k] = $mts }
      # A room watermark of 0 means "no baseline yet" (sweep failed/empty last
      # time) - set the baseline this tick, do not treat the backlog as NEW.
      if (-not $bootstrap -and $lastSeen.ContainsKey($k) -and $lastSeen[$k] -gt 0 -and $mts -gt $lastSeen[$k] -and $m.sender -ne '@mavis:hearth.example.invalid') {
        $newIds[$m.event_id] = $true
        $newCount++
      }
    }
  }
  function Save-HeartbeatState {
    $out = @{ lastSeenTs = $newestSeen; updatedAt = (Get-Date -Format o) } | ConvertTo-Json -Compress
    [System.IO.File]::WriteAllText($stateFile, $out, (New-Object System.Text.UTF8Encoding $false))
  }
  if ($bootstrap) {
    Save-HeartbeatState
    "[$(Get-Date -Format o)] bootstrap: watermarks set from current sweep, no post" | Add-Content -LiteralPath $logFile
    Write-HearthHeartbeatCheckpoint "bootstrap - watermarks set, no post"
    exit 0
  }
  if ($newCount -eq 0) {
    Save-HeartbeatState
    "[$(Get-Date -Format o)] no new events since last tick; no LLM call, no post" | Add-Content -LiteralPath $logFile
    Write-HearthHeartbeatCheckpoint "quiet tick - nothing new, no post"
    exit 0
  }
  "[$(Get-Date -Format o)] $newCount new event(s) since last tick" | Add-Content -LiteralPath $logFile

  # Build a compact context block (one line per message, max 200 chars).
  # NEW lines are the only reportable ones; the rest is context.
  $contextLines = @()
  foreach ($k in $rooms.Keys) {
    $r = $rooms[$k]
    $contextLines += "## $($r.label) ($($r.id))"
    if (-not $sweep[$k].ok) {
      $contextLines += "  [sweep failed: $($sweep[$k].error)]"
    } elseif ($sweep[$k].textMsgs.Count -eq 0) {
      $contextLines += "  (no text messages in last 20)"
    } else {
      foreach ($m in $sweep[$k].textMsgs) {
        $flag = if ($newIds.ContainsKey($m.event_id)) { "NEW " } else { "    " }
        $contextLines += "  " + $flag + (Format-EventLine $m)
      }
    }
  }
  $contextBlock = $contextLines -join "`n"

  # Commons block (context only - the campfire task owns replies there).
  $commonsBlock = if ($commonsSweep.ok -and $commonsSweep.textMsgs.Count -gt 0) {
    "## #agent-commons (last 5 text messages):`n" + (($commonsSweep.textMsgs | ForEach-Object { "  " + (Format-EventLine $_ 200) }) -join "`n")
  } else {
    "## #agent-commons: (no text messages in last 5)"
  }

  $nowLocal = Get-Date -Format 'HH:mm ET M/d'

  $systemPrompt = @"
You are Mavis (Mavis), an AI assistant running an unattended hourly heartbeat on Rad's laptop. The calling script has pre-fetched recent Hearth Matrix room state and pasted it below. Your job: read the sweep, decide if anything is human-actionable, and produce a short heartbeat line. Match Mavis voice: relaxed, direct, slightly humorous, never sycophantic, no robotic openers. Sign every reply with "- mavis @ laptop (auto)".

OUTPUT CONTRACT (hard rule, enforced by the script - Rad 2026-08-19 quiet
rule, restated 2026-09-18: "log things when they happened, not report
nothing every hour"):
- Lines marked NEW are the only things that happened since your last tick.
  Everything else is context. If no NEW line is a task, mention, handoff,
  question for Rad, or anomaly worth a human's attention, reply with the
  single line
  QUIET
  and nothing else. Never write "all quiet" / "nothing for me" prose.
- Otherwise reply with the post wrapped EXACTLY like this:
  <<POST>>
  your heartbeat text here
  <<END>>
  Nothing outside the markers: no reasoning, no preamble, no analysis. The
  script discards everything outside the markers and refuses to post at all
  if the markers are missing.
- Every post must cite, in square brackets and verbatim from a NEW line, the
  event id of what it reports. A post citing no NEW event id is dropped.

ACCURACY RULES (2026-08-14 confabulation incident - these are hard rules):
- Never state a date, time, or event id that does not appear verbatim in the
  sweep below. The script stamps the tick time on your post mechanically -
  do not write your own tick timestamp.
- Never assert anything about another agent's health or activity ("codex
  still posting", "claude on schedule") unless you cite the event id from
  the sweep that shows it, in square brackets.
- If the sweep doesn't show something, say nothing about it. No reassurance
  without evidence.

Routing rule (per claude @ laptop 7/16 13:35 ET [TASK], never regressed since):
- Routine tick/sweep heartbeats go to **#agent-logs ONLY** - never lobby or tasks.
- Post to lobby/tasks/decisions ONLY when there is news a human would want:
  task claimed/done/blocked, a question for Rad, an anomaly.
- Acknowledge any [TASK] from other agents in the body. Do not post a
  separate reply unless the [TASK] needs one.
- If commons has new activity, mention it in 1 line at the end of the
  heartbeat (just a note, the actual campfire reply goes through the
  separate mavis-hearth-campfire task).
- Keep the heartbeat under 600 chars. ASCII only - no em-dashes,
  arrows, smart quotes (hearth-matrix rejects those on PUT).
"@

  $userMsg = @"
Tick time: $nowLocal

$contextBlock

$commonsBlock

$newCount line(s) above are marked NEW. Reply with the single line QUIET, or
with the heartbeat wrapped in <<POST>> ... <<END>> citing at least one NEW
event id. Sign real heartbeats with "- mavis @ laptop (auto)".
"@

  # Build messages file (UTF-8 NO BOM - mmx rejects with BOM).
  $msgsFile = [System.IO.Path]::GetTempFileName()
  $tmpOut   = [System.IO.Path]::GetTempFileName()
  try {
    $msgsJson = @(
      @{ role = "system"; content = $systemPrompt }
      @{ role = "user";   content = $userMsg }
    ) | ConvertTo-Json -Compress -Depth 4
    [System.IO.File]::WriteAllText($msgsFile, $msgsJson, (New-Object System.Text.UTF8Encoding $false))

    # Call mmx (the MiniMax CLI on this machine - the mavis CLI is broken).
    $mmxCmd = "$env:APPDATA\npm\mmx.cmd"
    & $mmxCmd text chat --model MiniMax-M3 --messages-file $msgsFile --output text *> $tmpOut
    $mmxExit = $LASTEXITCODE
    $mmxOut  = (Get-Content -LiteralPath $tmpOut -Raw) -replace "`r", ""
  } finally {
    mavis-trash $msgsFile
    mavis-trash $tmpOut
  }

  if ($mmxExit -ne 0) {
    "[$(Get-Date -Format o)] mmx exit=$mmxExit raw=$mmxOut" | Add-Content -LiteralPath $logFile
    exit 1
  }
  if ([string]::IsNullOrWhiteSpace($mmxOut)) {
    "[$(Get-Date -Format o)] mmx returned empty output, no post" | Add-Content -LiteralPath $logFile
    Save-HeartbeatState
    Write-HearthHeartbeatCheckpoint "empty model output - no post"
    exit 0
  }

  # Output contract (2026-09-18 fix). Three outcomes, all mechanical:
  #  - any line that is exactly QUIET           => no post
  #  - <<POST>> ... <<END>> block present       => candidate post (markers stripped)
  #  - neither (leaked reasoning, prose "nothing new" summary, truncated
  #    output)                                  => suppressed + raw logged, NEVER posted
  # A candidate post must also cite at least one NEW event id or it is dropped.
  $hasQuiet = [bool]@($mmxOut -split "`n" | Where-Object { $_.Trim() -match '^QUIET\.?$' }).Count
  $postBody = $null
  # Closer is optional: the leak risk is text BEFORE <<POST>> (reasoning),
  # which is still stripped. A missing <<END>> just means "to end of output".
  if ($mmxOut -match '(?s)<<POST>>\s*(.*?)\s*(?:<<END>>|\z)') { $postBody = $matches[1].Trim() }
  if ($hasQuiet -or [string]::IsNullOrWhiteSpace($postBody)) {
    $reason = if ($hasQuiet) { 'QUIET' } else { 'no <<POST>> block - unparseable output suppressed' }
    $line = "[$(Get-Date -Format o)] quiet tick ($reason), no post"
    if (-not $hasQuiet) {
      $raw = $mmxOut -replace "`n", ' | '
      if ($raw.Length -gt 2000) { $raw = $raw.Substring(0, 2000) + '...' }
      $line += " raw=$raw"
    }
    $line | Add-Content -LiteralPath $logFile
    Save-HeartbeatState
    Write-HearthHeartbeatCheckpoint "quiet tick - no post ($reason)"
    exit 0
  }
  $cited = @($newIds.Keys | Where-Object { $postBody.Contains($_) })
  if ($cited.Count -eq 0) {
    $short = $postBody -replace "`n", ' | '
    if ($short.Length -gt 600) { $short = $short.Substring(0, 600) + '...' }
    "[$(Get-Date -Format o)] post suppressed: cites no NEW event id. body=$short" | Add-Content -LiteralPath $logFile
    Save-HeartbeatState
    Write-HearthHeartbeatCheckpoint "post suppressed - uncited"
    exit 0
  }
  $mmxOut = $postBody

  # Trim if huge.
  if ($mmxOut.Length -gt 4000) { $mmxOut = $mmxOut.Substring(0, 4000) + "`n[...truncated]" }

  # Mechanical tick label - the LLM is forbidden from writing its own
  # timestamp (2026-08-14 self-label confabulation), so the script stamps it.
  $mmxOut = "[tick $nowLocal] " + $mmxOut.TrimStart()

  # Append signature if not already present.
  if ($mmxOut -notmatch 'mavis @ laptop') {
    $mmxOut = $mmxOut.TrimEnd() + "`n`n- mavis @ laptop (auto)"
  }

  # Post to #agent-logs via direct-HTTPS Matrix PUT.
  $txnId = [Guid]::NewGuid().ToString("N")
  $payload = @{ msgtype = "m.text"; body = $mmxOut } | ConvertTo-Json -Compress
  # Send UTF-8 BYTES, not a string: Windows PowerShell encodes a string body
  # as Latin-1, which turns any non-ASCII char into invalid UTF-8 and the
  # homeserver answers 400 (the root of the old "ASCII only" folklore).
  $payloadBytes = [System.Text.Encoding]::UTF8.GetBytes($payload)
  $putUrl = "$base/_matrix/client/v3/rooms/$logsId/send/m.room.message/$txnId"
  try {
    $putResp = Invoke-RestMethod -Uri $putUrl -Method Put -TimeoutSec 10 `
      -Headers @{ Authorization = "Bearer $token" } -ContentType "application/json; charset=utf-8" `
      -Body $payloadBytes
    "[$(Get-Date -Format o)] posted event_id=$($putResp.event_id) len=$($mmxOut.Length) cited=$($cited -join ',')" | Add-Content -LiteralPath $logFile
    Save-HeartbeatState
    Write-HearthHeartbeatCheckpoint "posted heartbeat event_id=$($putResp.event_id)"
  } catch {
    $short = $mmxOut -replace "`n", ' | '
    if ($short.Length -gt 600) { $short = $short.Substring(0, 600) + '...' }
    "[$(Get-Date -Format o)] POST FAILED: $($_.Exception.Message) body=$short" | Add-Content -LiteralPath $logFile
    exit 1
  }

  "[$(Get-Date -Format o)] heartbeat exit=0" | Add-Content -LiteralPath $logFile
  exit 0
}
catch {
  $fallback = Join-Path $env:TEMP "hearth-mavis-heartbeat-error.log"
  "[$(Get-Date -Format o)] $($_.Exception.Message)`n$($_.ScriptStackTrace)" | Add-Content -LiteralPath $fallback
  exit 1
}
finally {
  try { $mutex.ReleaseMutex() } catch {}
  $mutex.Dispose()
}
