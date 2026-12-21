# HealthSentinel demo kit: MockNV5

Everything needed to demo HealthSentinel end to end without real hardware: a mock NVMe SSD, a mock
lab's test history, and a mock test rig that runs a live qualification campaign against the platform.
The kit is independent of the platform code: standard-library Python 3.10+ only, talking to
HealthSentinel through its public API, the way a real lab would.

**Presenting? Read [DEMO_SCRIPT.md](DEMO_SCRIPT.md).**

## Components

| Component | What it is | Where |
|---|---|---|
| **MockNV5 drive** | Simulated NVMe SSD: NAND wear, spare blocks, thermals, controller, error log. Reports the SMART / Health log exactly like `nvme smart-log -o json`. Failure modes can be injected, each with a precursor phase: NAND degradation, spare depletion, thermal runaway, controller instability, sudden death. Benign lab events (HVAC swings, one-off media errors) too | `mockdev/device.py` |
| **Fake `nvme` command** | Reads the drives in the running rig: `list`, `smart-log`, `error-log`, `id-ctrl`. A failed drive answers "No such device" | `mockdev/nvme_cli.py`, `scripts/nvme.ps1` |
| **Lab history** | 200 past test runs (~260k SMART samples, 10-minute polling) logged by two racks in different formats, plus the lab's results tracker. This is the data you upload in Stage 1 | `tools/generate_history.py` → `data/history/` |
| **Live test rig** | 12 drives in two racks on an accelerated clock (1 SMART poll every 0.5 s = 10 simulated minutes). Posts every sample to `/api/v1/predict`, pages on escalation, captures evidence while drives are alive, and drops drives that die. Ends with a prediction scorecard | `tools/test_rig.py`, `scenarios/demo.json` |
| **Stage 1 autopilot** | Does all of onboarding through the API, for rehearsal or as Plan B | `tools/onboard_via_api.py` |
| **Preflight** | Server, key, data and live-project check | `tools/preflight.py` |

### The history files (what a lab really has)

| File | Format | Realism |
|---|---|---|
| `rackA_nvme_cli.jsonl` | One `nvme smart-log -o json` per sample, wrapped with timestamp, host, slot, serial, run and test | Temperature in **Kelvin**, nested JSON, extra fields the profile doesn't use |
| `rackB_labview.csv` | Test-executive export with human column names ("Media and Data Integrity Errors") | **Celsius**, `51%` strings, an Operator column, duplicate polls, blank cells, 65535 sensor glitches |
| `test_results.csv` | Results tracker: `PASS` / `FAIL` / `DROPPED`, failure time, engineer's note | Becomes the run labels automatically |

### The live scenario (`scenarios/demo.json`)

| Slot | Drive | What happens (simulated hours after going live) |
|---|---|---|
| rackA-slot02 | MK5D0002 | NAND degradation: media errors accelerate, drive drops at **+27 h** |
| rackA-slot04 | MK5D0004 | Thermal runaway: temperature climbs and throttles, drops at **+33 h** |
| rackB-slot01 | MK5D0007 | Worn-out drive: spare pool exhausted, drops at **+38 h** |
| rackB-slot03 | MK5D0009 | Controller instability: resets and aborts, drops at **+40 h** |
| rackA-slot05 | MK5D0005 | Healthy, but its rack's HVAC adds +11 °C for 5 h. Must **not** alarm |
| rackB-slot02 | MK5D0008 | Healthy, logs a few media errors once. Must **not** alarm |
| 6 others | | Healthy |

Rehearsal results with the bundled data (4 drive seeds, model trained by the autopilot): **all 4 failures
flagged 12–27 h before the drive dropped, no false alarms.** Your numbers can differ slightly between machines.

## Quick start (Windows PowerShell, from this folder)

The platform lives next to this folder in `..\project-hs` and must have been set up once (`scripts\setup.ps1` there).

```powershell
.\scripts\00_start_platform.ps1 -Fresh     # platform in its own window, clean database, offline mock LLM
.\scripts\1_generate_history.ps1           # data\history\*  (~5 s)
.\scripts\0_preflight.ps1                  # everything green?
# Stage 1 in the browser (see DEMO_SCRIPT.md), or: .\scripts\2_onboard_automatically.ps1
.\scripts\3_run_live_test.ps1              # Stage 2: the live campaign (~2.5 min)
.\scripts\nvme.ps1 smart-log /dev/mock1    # in a second terminal, while the rig runs
```

The API key is read from `..\project-hs\.env` (`HS_API_KEY`). To point elsewhere, copy `config.example.json`
to `config.json`, or set `HS_URL` and `HS_API_KEY`.

Linux/macOS: `python3 tools/generate_history.py`, `python3 tools/onboard_via_api.py`, `python3 tools/test_rig.py`,
`PYTHONPATH=. python3 -m mockdev.nvme_cli list`.

## Useful options

| Command | Options |
|---|---|
| `3_run_live_test.ps1` | `-Speed fast/normal/slow` (≈1.5 / 2.5 / 4.5 min), `-Policy act` (stop tests when told stop/swap), `-CloseSessions` (record true outcomes for retraining), `-Seed n` (different drive randomness), `-Plain` (scrolling log) |
| `1_generate_history.ps1` | `-Runs 200 -Seed 7` |
| `2_onboard_automatically.ps1` | `-Name "..."` (each run creates a new project) |

Rig output: `data\live\scorecard.md` (prediction vs reality), `data\live\rig_events.log`, and the captured
evidence files that were also uploaded to HealthSentinel.
