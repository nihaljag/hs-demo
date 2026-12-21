# Plan B / rehearsal: do all of Stage 1 through the API (create project, upload, label, train, go live).
param([string]$Name = "Mock NVMe qualification lab", [int]$Epochs = 10)
. "$PSScriptRoot\_env.ps1"
& $Py @PyArgs (Tool "onboard_via_api.py") --name $Name --epochs $Epochs
