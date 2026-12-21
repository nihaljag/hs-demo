# Stage 2: run the live qualification campaign on 12 mock drives and stream it to HealthSentinel.
#   -Speed fast|normal|slow   ~1.5 / ~2.5 / ~4.5 minutes
#   -Policy observe|act       observe keeps failing drives running so the prediction can be proven
#   -Project <id>             defaults to the project onboarded last (data\project.json) or the only live one
#   -CloseSessions            afterwards, record true outcomes (feeds retraining from monitored DUTs)
param([ValidateSet("fast", "normal", "slow")][string]$Speed = "normal",
      [ValidateSet("observe", "act")][string]$Policy = "observe",
      [string]$Project = "", [int]$Seed = 4242, [switch]$CloseSessions, [switch]$Plain)
. "$PSScriptRoot\_env.ps1"
$tick = @{ fast = 0.25; normal = 0.5; slow = 1.0 }[$Speed]
$a = @((Tool "test_rig.py"), "--tick-seconds", $tick, "--policy", $Policy, "--seed", $Seed)
if ($Project) { $a += @("--project", $Project) }
if ($CloseSessions) { $a += "--close-sessions" }
if ($Plain) { $a += "--plain" }
& $Py @PyArgs @a
