param([string]$ProjectRoot=(Join-Path $env:USERPROFILE 'AI Projects'),[switch]$VerifyOnly)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'Hearth-Memory.ps1')
$mutex=[Threading.Mutex]::new($false,'Local\HearthReflection')
if (-not $mutex.WaitOne(0)) { exit 0 }
$logDir=Join-Path $env:LOCALAPPDATA 'Hearth\reflection'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile=Join-Path $logDir 'runner.log'
$runId=[guid]::NewGuid().ToString('N')
$started=[datetimeoffset]::UtcNow
$monitor=if($VerifyOnly){'hm-closeout-probe'}else{'nightly-reflection'}
$exitCode=1
try {
    Import-HearthAgentEnvironment (Join-Path $ProjectRoot 'hearth\secrets\agents\claude.env')
    Confirm-HearthIdentity 'claude' 'laptop (reflection)' | Out-Null
    # Read prior coverage before the agent replaces it.
    $prior=Get-HearthCheckpoint 'claude' 'laptop (reflection)' 'nightly-reflection'
    $tokenPath=Join-Path $env:USERPROFILE '.claude\headless-token.txt'
    if (Test-Path -LiteralPath $tokenPath) { $env:CLAUDE_CODE_OAUTH_TOKEN=(Get-Content -LiteralPath $tokenPath -Raw).Trim() }
    $prompt=Get-Content -LiteralPath (Join-Path $ProjectRoot 'hearth-reflection-prompt.md') -Raw
    $prompt += "`nRunner run_id: $runId`nStarted UTC: $($started.ToString('o'))`nPrior checkpoint updated_at: $($prior.updated_at)`nInclude this exact run_id in the required closeout checkpoint."
    if($VerifyOnly){
        $prompt="This is an HM closeout integration probe, run_id $runId. Do not read or post Matrix messages, execute other work, or append diaries/drawers. Use only hearth-memory tools: read memory_checkpoint_read(agent=claude,surface='laptop (reflection)',monitor='$monitor'), write memory_checkpoint with those same coordinates and content 'capture-v1; run_id=$runId; isolated runner closeout probe; no project work performed', read it back, then stop. The runner already verified bootstrap."
    }
    "[$($started.ToString('o'))] start run_id=$runId" | Add-Content -LiteralPath $logFile
    $OutputEncoding=[Text.UTF8Encoding]::new($false)
    Push-Location $ProjectRoot
    try {
        # Retain the existing allowed tools. No new runtime authority is granted.
        $priorPreference=$ErrorActionPreference
        $ErrorActionPreference='Continue'
        try { $output=$prompt | & claude -p --allowedTools 'Read,mcp__hearth-matrix__*,mcp__hearth-memory__*' 2>&1; $exitCode=$LASTEXITCODE }
        finally { $ErrorActionPreference=$priorPreference }
        # Do not persist raw provider output, prompts or memory contents in runner logs.
    } finally { Pop-Location }
    $closeoutId=''
    if ($exitCode -eq 0) {
        $closeout=Confirm-HearthRunCloseout 'claude' 'laptop (reflection)' $monitor $runId $started
        $closeoutId=$closeout.checkpoint_id
    }
    Save-HearthRunnerReceipt 'claude' 'laptop (reflection)' $monitor $runId $started.ToString('o') $exitCode $closeoutId | Out-Null
    "[$([datetimeoffset]::UtcNow.ToString('o'))] exit=$exitCode closeout_verified=$([bool]$closeoutId) run_id=$runId" | Add-Content -LiteralPath $logFile
} catch {
    $exitCode=1
    "[$([datetimeoffset]::UtcNow.ToString('o'))] FAILED run_id=$runId; HM closeout unverified; no secrets or provider response logged" | Add-Content -LiteralPath $logFile
} finally {
    try {$mutex.ReleaseMutex()} catch {}
    $mutex.Dispose()
}
exit $exitCode
