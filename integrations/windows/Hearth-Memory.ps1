# Shared verified closeout primitives. Never log request bodies or credentials.
function Invoke-HearthMemoryTool {
    param([string]$Name, [hashtable]$Arguments, [int]$Attempts = 1)
    if (-not $env:HEARTH_MEMORY_URL -or -not $env:HEARTH_MEMORY_TOKEN) { throw 'HM credentials unavailable' }
    $endpoint = $env:HEARTH_MEMORY_URL.TrimEnd('/') -replace '/mcp$', ''
    $payload = @{jsonrpc='2.0';id=1;method='tools/call';params=@{name=$Name;arguments=$Arguments}} | ConvertTo-Json -Depth 12 -Compress
    for ($attempt=1; $attempt -le $Attempts; $attempt++) {
        try {
            $response = Invoke-RestMethod -Uri "$endpoint/mcp" -Method Post -TimeoutSec 20 -Headers @{
                Authorization="Bearer $env:HEARTH_MEMORY_TOKEN";Accept='application/json, text/event-stream'
            } -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($payload))
            if ($response -is [string]) {
                $data = @($response -split "`n" | Where-Object {$_ -match '^data:\s*\{'})
                if (-not $data.Count) { throw 'HM response has no JSON envelope' }
                $response = ($data[-1] -replace '^data:\s*','') | ConvertFrom-Json
            }
            if ($response.error -or $response.result.isError -or -not $response.result) { throw 'HM tool rejected request' }
            if ($response.result.structuredContent) { return $response.result.structuredContent }
            $text = @($response.result.content | Where-Object {$_.type -eq 'text'})[0].text
            if (-not $text) { throw 'HM tool returned no data' }
            return ($text | ConvertFrom-Json)
        } catch {
            if ($attempt -eq $Attempts) { throw "HM $Name failed after $Attempts attempt(s); details withheld to protect credentials" }
            Start-Sleep -Seconds $attempt
        }
    }
}

function Import-HearthAgentEnvironment {
    param([string]$Path)
    foreach ($line in Get-Content -LiteralPath $Path) {
        if ($line -match '^([A-Z_]+)=(.*)$') { [Environment]::SetEnvironmentVariable($matches[1],$matches[2],'Process') }
    }
}

function Confirm-HearthIdentity {
    param([string]$Agent, [string]$Surface)
    $boot = Invoke-HearthMemoryTool 'memory_bootstrap' @{agent=$Agent;surface=$Surface;project='hearth';compact=$true} 2
    if ($boot.authenticated_as -ne $Agent) { throw 'HM authenticated identity mismatch' }
    return $boot
}

function Save-HearthOutcomeVerified {
    param([string]$Agent,[string]$Surface,[hashtable]$Arguments)
    if (-not $Arguments.idempotency_key) { throw 'A stable outcome idempotency key is required' }
    $boot = Confirm-HearthIdentity $Agent $Surface
    if (-not $boot.capabilities.memory_add_idempotency_key) { throw 'HM server lacks safe outcome retries' }
    # Copy arguments once, so all retries send precisely the same logical write.
    $payload = @{} + $Arguments
    $payload.added_by = $Surface
    $written = Invoke-HearthMemoryTool 'memory_add' $payload 3
    if (-not $written.drawer_id) { throw 'HM save returned no drawer ID' }
    $read = Invoke-HearthMemoryTool 'memory_get' @{drawer_id=$written.drawer_id} 2
    if ($read.content -cne $payload.content -or $read.source -cne $payload.source -or $read.added_by -ne $Agent) {
        throw 'HM outcome readback mismatch'
    }
    if (-not $read.is_current) { throw 'Saved outcome is no longer current; review its history' }
    return $read
}

function Get-HearthCheckpoint {
    param([string]$Agent,[string]$Surface,[string]$Monitor)
    $result = Invoke-HearthMemoryTool 'memory_checkpoint_read' @{agent=$Agent;surface=$Surface;monitor=$Monitor;limit=1} 2
    return @($result.entries | Where-Object {$_.surface -eq $Surface -and $_.monitor -eq $Monitor}) | Select-Object -First 1
}

function Save-HearthCheckpointVerified {
    param([string]$Agent,[string]$Surface,[string]$Monitor,[string]$Content)
    # This replaces one checkpoint. Retrying the identical payload cannot append duplicate drawers.
    $written = Invoke-HearthMemoryTool 'memory_checkpoint' @{agent=$Agent;surface=$Surface;monitor=$Monitor;content=$Content} 3
    $read = Get-HearthCheckpoint $Agent $Surface $Monitor
    if (-not $written.checkpoint_id -or $read.checkpoint_id -ne $written.checkpoint_id -or $read.content -cne $Content) {
        throw 'HM checkpoint readback mismatch'
    }
    return $read
}

function Confirm-HearthRunCloseout {
    param([string]$Agent,[string]$Surface,[string]$Monitor,[string]$RunId,[datetimeoffset]$Started)
    $read = Get-HearthCheckpoint $Agent $Surface $Monitor
    if (-not $read -or [datetimeoffset]$read.updated_at -lt $Started -or -not $read.content.Contains($RunId)) {
        throw 'Agent finished without a fresh HM closeout for this run'
    }
    return $read
}

function Save-HearthRunnerReceipt {
    param([string]$Agent,[string]$Surface,[string]$Monitor,[string]$RunId,[string]$Started,[int]$ExitCode,[string]$CloseoutId='')
    $receipt = @{run_id=$RunId;started_at=$Started;finished_at=[datetimeoffset]::UtcNow.ToString('o');
        process_exit=$ExitCode;closeout_verified=[bool]$CloseoutId;closeout_id=$CloseoutId;
        note='Runner receipt confirms process and HM closeout only; it does not certify the truth or completeness of project claims.'} | ConvertTo-Json -Compress
    return Save-HearthCheckpointVerified $Agent $Surface "$Monitor-runner" $receipt
}
