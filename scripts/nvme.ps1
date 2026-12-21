# Fake nvme-cli for the mock drives of the running rig, e.g.
#   .\scripts\nvme.ps1 list
#   .\scripts\nvme.ps1 smart-log /dev/mock1
#   .\scripts\nvme.ps1 smart-log /dev/mock1 -o json
#   .\scripts\nvme.ps1 error-log /dev/mock1
. "$PSScriptRoot\_env.ps1"
& $Py @PyArgs -m mockdev.nvme_cli @args
