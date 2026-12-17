$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot '..\integrations\windows\Hearth-Memory.ps1')
$env:HEARTH_MEMORY_URL='https://hm.invalid'
$env:HEARTH_MEMORY_TOKEN='synthetic-test-only'
$script:saved=$null
$script:failures=0
$script:reject=$false
$script:wrongReadback=$false
$script:calls=0
function Invoke-RestMethod {
    param($Uri,$Method,$TimeoutSec,$Headers,$ContentType,$Body)
    $script:calls++
    if($script:failures -gt 0){$script:failures--; throw 'synthetic transport failure'}
    $request=[Text.Encoding]::UTF8.GetString($Body) | ConvertFrom-Json
    $arg=$request.params.arguments
    if($script:reject){return @{result=@{isError=$true;content=@(@{type='text';text='rejected'})}}}
    switch($request.params.name){
        'memory_bootstrap' {$value=@{authenticated_as='codex'}}
        'memory_checkpoint' {
            $script:saved=@{checkpoint_id='checkpoint-test';surface=$arg.surface;monitor=$arg.monitor;content=$arg.content;updated_at=[datetimeoffset]::UtcNow.ToString('o')}
            $value=@{checkpoint_id='checkpoint-test'}
        }
        'memory_checkpoint_read' {
            if($script:wrongReadback){$value=@{entries=@(@{checkpoint_id='wrong';surface='laptop';monitor='test';content='wrong'})}}
            else {$value=@{entries=@($script:saved)}}
        }
        default {throw 'unexpected tool'}
    }
    return @{result=@{content=@(@{type='text';text=($value | ConvertTo-Json -Depth 10 -Compress)})}}
}
function Assert-Fails([scriptblock]$Action,[string]$Message){
    $failed=$false;try{& $Action | Out-Null}catch{$failed=$true};if(-not $failed){throw $Message}
}
Confirm-HearthIdentity 'codex' 'laptop' | Out-Null
Assert-Fails {Confirm-HearthIdentity 'mavis' 'laptop'} 'Wrong principal accepted'
$script:failures=1
$start=[datetimeoffset]::UtcNow
$saved=Save-HearthCheckpointVerified 'codex' 'laptop' 'test' 'run-123; verified Unicode: café'
if($saved.content -cne 'run-123; verified Unicode: café'){throw 'UTF-8 roundtrip failed'}
Confirm-HearthRunCloseout 'codex' 'laptop' 'test' 'run-123' $start | Out-Null
Assert-Fails {Confirm-HearthRunCloseout 'codex' 'laptop' 'test' 'run-456' $start} 'Old run accepted'
Assert-Fails {Confirm-HearthRunCloseout 'codex' 'laptop' 'test' 'run-123' ([datetimeoffset]::UtcNow.AddMinutes(1))} 'Stale checkpoint accepted'
$script:wrongReadback=$true
Assert-Fails {Save-HearthCheckpointVerified 'codex' 'laptop' 'test' 'run-789'} 'Bad readback accepted'
$script:wrongReadback=$false
$script:reject=$true
Assert-Fails {Invoke-HearthMemoryTool 'memory_checkpoint' @{}} 'Tool error treated as success'
$script:reject=$false
$receipt=Save-HearthRunnerReceipt 'codex' 'laptop' 'test' 'receipt-run' $start.ToString('o') 0 'checkpoint-test'
$parsed=$receipt.content | ConvertFrom-Json
if(-not $parsed.closeout_verified -or $parsed.run_id -ne 'receipt-run'){throw 'Receipt verification failed'}
Write-Output 'PASS: identity, transient retry, UTF-8, readback, run ID, freshness, tool errors, verified receipt'
