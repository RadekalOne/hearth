param(
  [Parameter(Mandatory=$true)][string]$SourcePath,
  [Parameter(Mandatory=$true)][string]$StagedPath
)
$ErrorActionPreference='Stop'
$staged=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($StagedPath)
if ([IO.Path]::GetExtension($staged) -ne '.mjs' -or (Test-Path -LiteralPath $staged)) {
  throw 'Use a new .mjs staging path. The installed watcher is left in place.'
}
function Read-Module([string]$File) {
  $item=Get-Item -LiteralPath $File
  return ([IO.File]::ReadAllText($item.FullName) -replace '\r\n', [string][char]10)
}
$source=Read-Module $SourcePath
$reviewed=Read-Module (Join-Path $PSScriptRoot 'codex-mention-watch.mjs')
# Accept only the two audited desktop versions, the original public snapshot
# and the bundled watcher itself. Unknown local changes require manual review.
$known=@(
  'ce6e20a7ba4f9e1ffaed52a12515ef0c5c0db81f953433d15a8ff86f64fb8cd8',
  '0dd54295e467155689acfe8c3df0c41d32c3370a79dc4be2c2bb0b2c517e0e8f',
  '4a1f9a97e95ea298a49e97a4a6f85f8129dffadec0c9f024be71e660c103b85d'
)
$hash=[Security.Cryptography.SHA256]::Create()
try {
  $digest=[BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($source))).Replace('-','')
} finally { $hash.Dispose() }
if ($source -cne $reviewed -and $digest -notin $known) {
  throw 'Unrecognized watcher version. Review local changes before migrating.'
}
# Stage one canonical implementation instead of patching receipt logic twice.
$stream=[IO.File]::Open($staged,[IO.FileMode]::CreateNew)
try {
  $bytes=[Text.Encoding]::UTF8.GetBytes($reviewed)
  $stream.Write($bytes,0,$bytes.Length)
} finally { $stream.Dispose() }
& node --check $staged
if ($LASTEXITCODE -ne 0) { throw 'Staged watcher failed syntax validation.' }
Get-Item -LiteralPath $staged
