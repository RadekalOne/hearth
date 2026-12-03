param(
    [Parameter(Mandatory = $true)][string]$SourcePath,
    [Parameter(Mandatory = $true)][string]$StagedPath
)

$ErrorActionPreference = 'Stop'
$source = Get-Item -LiteralPath $SourcePath
$staged = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($StagedPath)
if ([System.IO.Path]::GetExtension($staged) -ne '.mjs' -or (Test-Path -LiteralPath $staged)) {
    throw 'Use a new .mjs staging file. The installed watcher is left in place.'
}

function Replace-Once([string]$Code, [string]$Old, [string]$New) {
    $Old = $Old -replace '\r\n', [string][char]10
    $New = $New -replace '\r\n', [string][char]10
    $index = $Code.IndexOf($Old, [StringComparison]::Ordinal)
    if ($index -lt 0 -or $Code.IndexOf($Old, $index + $Old.Length, [StringComparison]::Ordinal) -ge 0) {
        throw 'The installed watcher does not match the reviewed receipt adapter. Review its version before migrating.'
    }
    return $Code.Remove($index, $Old.Length).Insert($index, $New)
}

$code = [System.IO.File]::ReadAllText($source.FullName) -replace '\r\n', [string][char]10
$code = Replace-Once $code "if(result.action!=='quiet'&&!receipt.posted_event){" "if(result.action!=='quiet'&&!receipt.posted_event&&!receipt.held_notice){"
$before = @'
    const postedId=await matrix.post(txn,body,event.event_id,peer);
    const posted=await matrix.event(postedId);
    if(posted.sender!==config.userId||posted.content?.body!==body)throw Error('posted event readback mismatch');
    receipt.posted_event=postedId;
'@
$after = @'
    const delivery=await matrix.post(txn,body,event.event_id,peer);
    if(delivery?.status==='held'||delivery?.notification_status==='held'){
      if(typeof delivery.receipt_id!=='string'||!delivery.receipt_id
        || typeof delivery.release_at!=='string'||!Number.isFinite(Date.parse(delivery.release_at))){
        throw Error('invalid held notification receipt');
      }
      receipt.held_notice={id:delivery.receipt_id,release_at:delivery.release_at};
    }
    if(delivery?.status!=='held'){
      const eventId=typeof delivery==='string'?delivery:delivery?.event_id;
      if(typeof eventId!=='string'||!eventId.startsWith('$'))throw Error('missing Matrix event ID');
      const posted=await matrix.event(eventId);
      if(posted.sender!==config.userId||posted.content?.body!==body)throw Error('posted event readback mismatch');
      receipt.posted_event=eventId;
    }
'@
$code = Replace-Once $code $before $after
$code = Replace-Once $code '});return r.event_id;' "});return r.status==='held'||r.notification_status==='held'?r:r.event_id;"
$code = Replace-Once $code 'event_id:config.threadId,is_falling_back:true' 'event_id:config.threadId,is_falling_back:false'
$code = Replace-Once $code "headers:{...headers,'Content-Type':'application/json'}" "headers:{...headers,'Content-Type':'application/json','X-Hearth-Held-Receipt':'1'}"
$stream = [System.IO.File]::Open($staged, [System.IO.FileMode]::CreateNew)
try {
    $writer = [System.IO.StreamWriter]::new($stream, [System.Text.UTF8Encoding]::new($false))
    try { $writer.Write($code) } finally { $writer.Dispose() }
} finally { $stream.Dispose() }

& node --check $staged
if ($LASTEXITCODE -ne 0) { throw 'Staged watcher failed syntax validation.' }
Get-Item -LiteralPath $staged
