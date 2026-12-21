# Generate the mock lab's test history (upload these files in Stage 1, step 2).
param([int]$Runs = 200, [int]$Seed = 7)
. "$PSScriptRoot\_env.ps1"
& $Py @PyArgs (Tool "generate_history.py") --runs $Runs --seed $Seed
if ($LASTEXITCODE -eq 0) { Write-Host "`nFiles to upload: $(Join-Path $Root "data\history")" -ForegroundColor Green }
