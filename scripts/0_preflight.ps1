# Check the platform is reachable, the API key works, data exists, and which projects are live.
. "$PSScriptRoot\_env.ps1"
& $Py @PyArgs (Tool "preflight.py")
