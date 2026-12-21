# HealthSentinel demo runbook

**Story in one line:** a reliability lab brings its old test logs, HealthSentinel learns how *their* drives fail,
and on the next qualification run it warns about dying drives many hours before they drop, while capturing the
evidence that is usually lost.

**Total:** about 15 minutes plus Q&A.

| Act | What the audience sees | Time |
|---|---|---|
| 0 | The problem (your slide) | 1 min |
| 1 | Meet the mock device and the lab's messy history | 2 min |
| 2 | **Stage 1, Onboard:** project, SMART parameters, data, labels, training, go live | 6 min |
| 3 | **Stage 2, Monitor:** live campaign, early warnings, drops, evidence | 5 min |
| 4 | Close the loop | 1 min |

---

## Before the demo

**The day before**
- [ ] Platform set up: `..\project-hs\scripts\setup.ps1` (once). Dashboard built: `npm run build` in `project-hs\frontend`.
- [ ] Full rehearsal: run all acts once. The autopilot (`2_onboard_automatically.ps1`) is fine for a quick check.
- [ ] Optional: put a real LLM in `project-hs\.env` (`HS_LLM_BASE_URL`, `HS_LLM_API_KEY`, `HS_LLM_MODEL`) and start
      with `-RealLLM` for written incident summaries. The offline mock LLM works without network.

**30 minutes before**
1. Stop any running HealthSentinel window.
2. `.\scripts\00_start_platform.ps1 -Fresh`. This gives a clean database (the old one is kept as a backup). Wait for "Application startup complete".
3. `.\scripts\1_generate_history.ps1`, then `.\scripts\0_preflight.ps1`: everything green, "live projects: none yet".
4. **Plan B project:** `.\scripts\2_onboard_automatically.ps1 -Name "Backup lab"`. This takes about 2 minutes and gives you a
   trained project to fall back on (see Plan B). It shows in Stage 2; that's fine, you can say "a lab we onboarded earlier".
   Skip this if you prefer an empty Stage 2 at the start.
5. Browser: http://localhost:8000, signed in, zoom 90%. Keep File Explorer open at `healthsentinel-demo\data\history`.
6. Terminal 1 at `healthsentinel-demo`, large font, at least 100 characters wide. Terminal 2 for the `nvme` command.

---

## Act 1: the device and the data (2 min)

**Say:** "We don't have a lab here, so I brought one. MockNV5 is a simulated NVMe SSD. It wears, retires blocks,
heats up, and fails in the ways real drives fail. It reports exactly what `nvme smart-log` reports."

Show `data\history` in File Explorer:
- **rackA_nvme_cli.jsonl:** "Rack A's scripts saved the raw nvme-cli JSON. Temperatures are in Kelvin."
- **rackB_labview.csv:** open it. "Rack B's test executive exports a spreadsheet: different column names,
  Celsius, percent signs, an operator column, duplicates and glitches. This is what real lab data looks like."
- **test_results.csv:** "And the results tracker: pass, fail, dropped, and a note."

**Say:** "200 past test runs, 260 thousand SMART samples. In about a third of them a drive failed, and in most of
those the evidence of *why* was gone with the drive."

---

## Act 2: Stage 1, Onboard (6 min)

1. **Overview** (landing page). "Two stages. On the left we teach HealthSentinel about a device type; on the right
   we monitor it. Monitoring is empty because nothing is onboarded yet."
2. **Start a new project:** name it `Gen5 qualification lab`. Keep **A device template: NVMe SSD**. **Create project**.
3. **Step 1, Health parameters.** Scroll slowly.
   - "All 17 SMART fields are pre-filled: type, unit, valid range, and the column names they appear under in
     different tools. That's how rack A's `avail_spare` and rack B's 'Available Spare' become the same thing."
   - Failure rules: "spare below threshold or a critical warning means failed; new media errors mean degraded."
   - Prediction settings: "warn up to 24 hours ahead, 10-minute polling, the model reads the last 8 hours."
   - "For a non-NVMe device you'd define these yourself, or upload a sample file and get a draft."
   - **Confirm and save parameters**, then **Continue to step 2**.
4. **Step 2, Provide data.** Choose all three files in `data\history` and click **Upload and check columns** (10–30 s).
   - On the mapping review: "Every column was matched automatically. The ones we don't need, Operator and some
     thermal-sensor counters, are ignored." **Confirm mapping and clean data** (about 20–40 s).
   - Point at the cleaning summary: duplicates removed, Kelvin converted, glitches nulled, gaps filled.
5. **Step 3, Label runs.** "Outcomes came straight from the results tracker: about 76 failed, 124 passed."
   Open one failed run (filter: Failed). Point at the media errors or spare climbing before the failure line.
   Optional: drag across a range and click **Degraded** to show manual labeling.
6. **Step 4, Train model → Start training.** About 2 minutes on a laptop. **Fill the time:**
   - "It's training locally on this CPU: a recurrent neural network that reads the last 8 hours of SMART
     history, plus a second network that learns what healthy looks like, to flag anything unfamiliar."
   - "It holds back 15% of the drives entirely and tests on those, so the numbers you'll see are on drives it never saw."
   - "Alert thresholds are tuned by replaying held-out runs the way monitoring will, trading early warnings against false alarms."
7. When done, open **Results**: "On drives it had never seen, it warned about most failures roughly a day ahead.
   The misses are sudden deaths. No health data predicts those, and it says so instead of hiding them."
8. **Step 5, Go live → Put in service.** "Until this click, Stage 2 refuses this project. Now it's live."
   Copy the **project id** from the header (e.g. `gen5-qualification-lab`).

---

## Act 3: Stage 2, Monitor (5 min)

Arrange the browser (**Live fleet**) and terminal 1 side by side.

```powershell
.\scripts\3_run_live_test.ps1 -Project gen5-qualification-lab
```

**Say while it back-fills (~10 s):** "This is the lab's test executive. Twelve drives in two racks. Every 10
minutes it reads SMART, as it always did, and now also sends it to HealthSentinel. A second of ours is 20 minutes of test time."

What happens at **normal** speed (times after "Rig is live"):

| ≈ Real time | Test time | Event | What to do or say |
|---|---|---|---|
| 0–30 s | 0–10 h | All green | "Risk per drive, updated every poll. Healthy drives sit at a few percent." |
| ~35 s | ~11 h | **rackA-slot02 MK5D0002** → watch, then warning; engineer paged; evidence captured | Click its slot. Show the risk chart rising, *what drives this prediction* (media errors), the decision and reason. "It just ran nvme error-log and telemetry-log while the drive can still answer." |
| ~45 s | ~15 h | **rackB-slot01 MK5D0007** (worn-out) warns | "Available spare is still healthy-looking. Rules wouldn't fire for hours yet." |
| 35–55 s | 12–17 h | **rackA-slot05** HVAC +11 °C | "Its rack's air conditioning hiccuped. Temperature jumped, and nothing alarmed. That matters as much as catching failures." |
| ~60 s | ~20 h | **rackA-slot04** thermal and **rackB-slot03** controller warn | Open **Alerts**: four alerts, each with an action and a reason. |
| ~80 s | 27 h | **MK5D0002 DROPPED** | Terminal 2: `.\scripts\nvme.ps1 smart-log /dev/mock1`, which answers "No such device". "That's what the engineer usually gets. But HealthSentinel already has everything." Open the DUT and **Download evidence bundle**: telemetry and predictions CSV, alert timeline, error log, telemetry blob. |
| 100–120 s | 33–40 h | The other three drop | The fleet shows them as silent; alerts escalate to "now silent". |
| ~2.5 min | 44 h | **Scorecard** in the terminal | "Every failing drive was flagged 12 to 27 hours before it dropped. None of the healthy ones was." |

**If you have time:** on an alert, **Resolve: real failure**. "This feedback becomes training data."

---

## Act 4: close the loop (1 min)

"Every confirmed outcome makes the next model better." Show it in either of two ways:
- run the rig once more with `-CloseSessions` (fast speed), or close one DUT's session from its page, then
- **Stage 1 → project → step 2 → Create dataset from closed sessions** → retrain.

---

## Plan B

| If… | Then |
|---|---|
| Upload or training is slow or fails | Switch to the **Backup lab** project made with the autopilot. Run `3_run_live_test.ps1 -Project backup-lab`. |
| The server window shows an error | Restart it with `00_start_platform.ps1` (without `-Fresh`); projects and models persist. An interrupted training is marked failed; start it again. |
| "API key rejected" | The kit reads `HS_API_KEY` from `..\project-hs\.env`. Put the same key into `config.json`. |
| The rig says "not onboarded" | Step 5 wasn't done, or the wrong `-Project` was given. `0_preflight.ps1` lists live projects. |
| The console looks garbled | Use `-Plain` for a scrolling log, or widen the terminal. |
| You need more time to talk | `-Speed slow` (≈4.5 min). |

## Q&A cheat sheet

- **Is the neural network running in the cloud?** No. Training and every prediction run locally on this machine in PyTorch.
  The LLM is optional, only writes summaries and makes the escalation call within safety rules, and any OpenAI-compatible
  endpoint works, including a local one.
- **Can the LLM hide a failure?** No. It can escalate more, never less: failure rules and critical risk always escalate.
  If it's down, deterministic rules decide.
- **What about real drives?** The rig code is the integration. Swap the mock `smart_log()` for
  `subprocess.check_output(["nvme","smart-log",dev,"-o","json"])`; the API call is the same.
- **Other devices?** Every NVMe-specific detail lives in the project's health parameters. A PSU, DRAM or HDD project
  defines its own metrics, or drafts them from a sample file.
- **Sudden deaths?** Not predictable from health data. The evaluation reports them as misses on purpose.
- **Is this data real?** It's simulated, with realistic failure physics and messy formats. The numbers will differ on
  real lab data; that's what Stage 1 measures before anything goes live.

## Reset between rehearsals

`00_start_platform.ps1 -Fresh` (stop the server window first) gives a clean platform. The rig closes its own
earlier sessions on every run, so re-running Act 3 alone needs no reset.
