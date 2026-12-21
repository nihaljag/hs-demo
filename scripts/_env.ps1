# Shared: find a Python 3 to use (the platform's venv first, then py / python).
$Root = Split-Path $PSScriptRoot -Parent
$candidates = @((Join-Path $Root "..\project-hs\.venv\Scripts\python.exe"))
$Py = $null
foreach ($c in $candidates) { if (Test-Path $c) { $Py = (Resolve-Path $c).Path; break } }
if (-not $Py) { if (Get-Command py -ErrorAction SilentlyContinue) { $Py = "py"; $PyArgs = @("-3") } else { $Py = "python" } }
if (-not $PyArgs) { $PyArgs = @() }
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONPATH = $Root          # lets "python -m mockdev..." work from any directory
function Tool($name) { Join-Path $Root "tools\$name" }
