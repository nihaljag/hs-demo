# Start the HealthSentinel platform (sibling folder ..\project-hs) in its own window.
#   -Fresh     move the platform's database aside first (kept as backend\data_backup_<time>) for a clean demo
#   -RealLLM   use the LLM configured in project-hs\.env instead of the offline mock LLM
param([switch]$Fresh, [switch]$RealLLM)
$Platform = Resolve-Path (Join-Path $PSScriptRoot "..\..\project-hs")
if ($Fresh) {
  $data = Join-Path $Platform "backend\data"
  if (Test-Path $data) {
    $bak = Join-Path $Platform ("backend\data_backup_" + (Get-Date -Format "yyyyMMdd_HHmmss"))
    try { Move-Item $data $bak -ErrorAction Stop; Write-Host "Previous platform data moved to $bak" }
    catch { Write-Host "Could not move $data. Stop the running HealthSentinel server first, then retry." -ForegroundColor Red; exit 1 }
  }
}
$run = Join-Path $Platform "scripts\run.ps1"
$argList = "-NoExit -ExecutionPolicy Bypass -File `"$run`"" + $(if ($RealLLM) { "" } else { " -MockLLM" })
Start-Process powershell -ArgumentList $argList
Write-Host "Platform starting in a new window (takes ~20 s). Then open http://localhost:8000"
