param(
  [Parameter(Mandatory=$true)][string]$ConfigPath,
  [Parameter(Mandatory=$true)][string]$ModulePath,
  [Parameter(Mandatory=$true)][string]$NodeExe,
  [Parameter(Mandatory=$true)][string]$ReceiptDirectory,
  [Parameter(Mandatory=$true)][string]$ExpectedComputer
)
$ErrorActionPreference='Stop'
if($env:COMPUTERNAME -cne $ExpectedComputer){throw 'Unexpected desktop; no task changed'}
foreach($file in @($ConfigPath,$ModulePath,$NodeExe)){
  if(-not (Test-Path -LiteralPath $file -PathType Leaf)){throw 'Required installed file missing'}
  if($file -notmatch '^[A-Za-z]:[\\/]'){throw 'Use absolute local paths for installation'}
}
$bundled=Join-Path $PSScriptRoot 'codex-mention-watch.mjs'
if((Get-FileHash -LiteralPath $ModulePath).Hash -ne (Get-FileHash -LiteralPath $bundled).Hash){
  $installedText=[IO.File]::ReadAllText($ModulePath).Replace("`r`n","`n")
  $bundledText=[IO.File]::ReadAllText($bundled).Replace("`r`n","`n")
  if(-not [string]::Equals($installedText,$bundledText,[StringComparison]::Ordinal)){
    throw 'ModulePath must match the reviewed watcher'
  }
}
& $NodeExe $bundled --check-config $ConfigPath
if($LASTEXITCODE -ne 0){throw 'Watcher configuration validation failed'}
New-Item -ItemType Directory -Force -Path $ReceiptDirectory|Out-Null
$taskName='Hearth notifier (codex-desktop)'
$before=@{}
function Hash-Text([string]$Text){
  $hash=[Security.Cryptography.SHA256]::Create()
  try{return [BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text))).Replace('-','').ToLowerInvariant()}
  finally{$hash.Dispose()}
}
foreach($task in Get-ScheduledTask|Where-Object {$_.TaskName -like 'Hearth*' -and $_.TaskName -ne $taskName}){
  $xml=Export-ScheduledTask -TaskName $task.TaskName -TaskPath $task.TaskPath
  $before[$task.TaskName]=Hash-Text $xml
  $safe=$task.TaskName -replace '[^A-Za-z0-9-]','_'
  [IO.File]::WriteAllText((Join-Path $ReceiptDirectory ($safe+'.xml')),$xml,[Text.UTF8Encoding]::new($false))
}
$existing=Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if($existing){
  throw 'Task name already exists; inspect its full definition before any explicit update. No reuse or overwrite.'
}else{
  $user=[Security.Principal.WindowsIdentity]::GetCurrent().Name
  $arguments='--headless "'+$NodeExe+'" "'+$ModulePath+'" "'+$ConfigPath+'"'
  $action=New-ScheduledTaskAction -Execute (Join-Path $env:SystemRoot 'System32\conhost.exe') -Argument $arguments -WorkingDirectory (Split-Path -Parent $ConfigPath)
  $trigger=New-ScheduledTaskTrigger -AtLogOn -User $user
  $principal=New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
  $settings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
  $settings.Enabled=$false
  Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Scoped Hearth 2 @codex read-only mention wake; no merge, deployment or unattended edits.'|Out-Null
}
foreach($name in $before.Keys){
  if((Hash-Text (Export-ScheduledTask -TaskName $name)) -cne $before[$name]){throw 'An unrelated Hearth task definition changed; inspect receipts'}
}
if((Get-ScheduledTask -TaskName $taskName).State -ne 'Disabled'){throw 'Expected a disabled task after registration'}
$receipt=[ordered]@{computer=$env:COMPUTERNAME;task=$taskName;at=(Get-Date).ToUniversalTime().ToString('o');module_sha256=(Get-FileHash -LiteralPath $ModulePath -Algorithm SHA256).Hash.ToLowerInvariant();preserved_tasks=$before;created_new=(-not[bool]$existing);state=[string](Get-ScheduledTask -TaskName $taskName).State}
$receipt|ConvertTo-Json -Depth 6|Set-Content -LiteralPath (Join-Path $ReceiptDirectory 'installation.json') -Encoding UTF8
[pscustomobject]@{task=$taskName;state=$receipt.state;preserved_count=$before.Count;module_sha256=$receipt.module_sha256}|ConvertTo-Json -Compress
