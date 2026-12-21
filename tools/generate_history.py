"""Generate the mock lab's test history: what a reliability lab would bring to Stage 1.

Runs a fleet of MockNV5 drives through past endurance, power-cycle, retention and combined-stress
campaigns (10-minute SMART polling), injects real-world failures and benign lab events, and writes
the result the way two different racks would have logged it:

  data/history/rackA_nvme_cli.jsonl   rack A host scripts: one `nvme smart-log -o json` per sample
                                      wrapped with timestamp/serial/slot/run (Kelvin temperatures)
  data/history/rackB_labview.csv      rack B test executive export: human column names, Celsius,
                                      '%' suffixes, an operator column, duplicates, blanks, glitches
  data/history/test_results.csv       the lab's results tracker: PASS / FAIL / DROPPED per run,
                                      failure time and engineer's failure note

  python tools/generate_history.py [--runs 200] [--seed 7]
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mockdev.device import Event, Fault, MockNvmeDrive, Workload  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "data" / "history"
TESTS = {"endurance": (14, 0.35), "combined_stress": (10, 0.25), "power_cycle": (7, 0.20), "retention": (10, 0.20)}
MODES = [("nand_degradation", 0.26), ("spare_depletion", 0.22), ("thermal_runaway", 0.18),
         ("controller_instability", 0.20), ("sudden_death", 0.14)]
NOTES = {
    "nand_degradation": ["Uncorrectable read errors climbing, drive dropped", "Media errors runaway, DUT lost"],
    "spare_depletion": ["Spare below threshold, drive went read-only", "Critical warning bit0, spare exhausted"],
    "thermal_runaway": ["Over-temperature shutdown", "Thermal throttling then dropped off bus"],
    "controller_instability": ["Controller resets, then no response", "Repeated aborts, link down"],
    "sudden_death": ["Drive dropped off PCIe bus, no warning", "Disappeared mid-run"],
}
HUMAN = {
    "critical_warning": "Critical Warning", "temperature": "Temperature", "avail_spare": "Available Spare",
    "spare_thresh": "Available Spare Threshold", "percent_used": "Percentage Used",
    "data_units_read": "Data Units Read", "data_units_written": "Data Units Written",
    "host_read_commands": "Host Read Commands", "host_write_commands": "Host Write Commands",
    "controller_busy_time": "Controller Busy Time", "power_cycles": "Power Cycles",
    "power_on_hours": "Power On Hours", "unsafe_shutdowns": "Unsafe Shutdowns",
    "media_errors": "Media and Data Integrity Errors", "num_err_log_entries": "Error Information Log Entries",
    "warning_temp_time": "Warning Comp. Temperature Time", "critical_comp_time": "Critical Comp. Temperature Time",
}


def pick(rng: random.Random, weighted):
    x, acc = rng.random() * sum(w for _, w in weighted), 0.0
    for v, w in weighted:
        acc += w
        if x <= acc:
            return v
    return weighted[-1][0]


def plan_run(rng: random.Random, k: int, fail_frac: float):
    test = pick(rng, [(t, w) for t, (_, w) in TESTS.items()])
    days = TESTS[test][0]
    planned_h = days * 24
    fault, events = None, []
    pct_used = None
    # ordinary lab life happens to every drive, failing or not: HVAC swings are rack-wide events
    for _ in range(rng.choice([0, 1, 1, 2, 3])):
        events.append(Event("hvac_bump", rng.uniform(0, planned_h), rng.uniform(2, 8), rng.uniform(5, 13)))
    if rng.random() < fail_frac:
        mode = pick(rng, MODES)
        fail_h = planned_h * rng.uniform(0.3, 0.95)
        onset_h = max(1.0, fail_h - rng.uniform(10, 60))
        fault = Fault(mode, onset_h, fail_h, rng.uniform(0.6, 1.4))
        if mode == "spare_depletion":
            pct_used = rng.uniform(80, 105)
    else:   # benign blips that must not be mistaken for failure precursors
        if rng.random() < 0.18:
            events.append(Event("media_blip", rng.uniform(0, planned_h), rng.uniform(2, 8), rng.uniform(0.02, 0.1)))
        if rng.random() < 0.10:
            events.append(Event("errlog_blip", rng.uniform(0, planned_h), rng.uniform(1, 6), rng.uniform(1, 4)))
        if rng.random() < 0.10:
            events.append(Event("spare_step", rng.uniform(0, planned_h), 1e9, rng.choice([1, 2])))
    rack = "rackA" if k % 2 == 0 else "rackB"
    return {"run_id": f"{test[:3].upper()}-{2400 + k}", "serial": f"MK5{rng.randrange(10**6, 10**7)}",
            "slot": f"{rack}-slot{1 + (k // 2) % 16:02d}", "rack": rack, "test": test, "planned_h": planned_h,
            "fault": fault, "events": events, "pct_used": pct_used, "seed": rng.randrange(10**9),
            "age_hours": rng.uniform(0, 6000), "capacity_tb": rng.choice([0.96, 1.92, 3.84, 7.68])}


def run_campaign(plan: dict, start: datetime, interval_min: int = 10):
    drive = MockNvmeDrive(plan["serial"], plan["seed"], capacity_tb=plan["capacity_tb"], age_hours=plan["age_hours"],
                          pct_used=plan["pct_used"], fault=plan["fault"], events=plan["events"])
    w = Workload.for_test(plan["test"], drive.rng)
    dt_h = interval_min / 60
    samples, t = [], 0.0
    while t < plan["planned_h"]:
        drive.tick(dt_h, w)
        t += dt_h
        if not drive.alive:
            break
        samples.append((start + timedelta(hours=t), drive.smart_log()))
    return samples, drive


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=int, default=200)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--fail-fraction", type=float, default=0.35)
    a = ap.parse_args(argv)
    rng = random.Random(a.seed)
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    epoch = datetime(2026, 5, 1, tzinfo=timezone.utc)

    fa = open(OUT / "rackA_nvme_cli.jsonl", "w", encoding="utf-8")
    fb = open(OUT / "rackB_labview.csv", "w", newline="", encoding="utf-8")
    wb = csv.writer(fb)
    wb.writerow(["Timestamp", "Serial Number", "Test Run", "Slot", "Test Name", "Operator"] + list(HUMAN.values()))
    results, n_rows, counts = [], 0, {"PASS": 0, "FAIL": 0, "DROPPED": 0}
    for k in range(a.runs):
        plan = plan_run(rng, k, a.fail_fraction)
        start = (epoch + timedelta(hours=rng.uniform(0, 24 * 180))).replace(minute=0, second=0, microsecond=0)
        samples, drive = run_campaign(plan, start)
        operator = rng.choice(["akumar", "spatel", "lchen", "rmehta"])
        for ts, smart in samples:
            n_rows += 1
            if plan["rack"] == "rackA":
                fa.write(json.dumps({"timestamp": ts.isoformat().replace("+00:00", "Z"), "host": f"{plan['slot'][:5]}-h{1 + (k // 32)}",
                                     "slot": plan["slot"], "serial": plan["serial"], "run_id": plan["run_id"],
                                     "test": plan["test"], "smart_log": smart}, separators=(",", ":")) + "\n")
            else:
                row = [ts.strftime("%Y-%m-%d %H:%M:%S"), plan["serial"], plan["run_id"], plan["slot"], plan["test"], operator]
                for key in HUMAN:
                    v = smart[key]
                    if key == "temperature":
                        v = v - 273                                    # this tool logs Celsius
                        if rng.random() < 0.0007:
                            v = 65535                                  # sensor glitch
                    if rng.random() < 0.003 and key in ("temperature", "avail_spare", "percent_used"):
                        v = ""                                         # dropped field
                    elif key == "percent_used":
                        v = f"{v}%"
                    row.append(v)
                wb.writerow(row)
                if rng.random() < 0.01:
                    wb.writerow(row)                                   # duplicate poll
        f = plan["fault"]
        if f is None:
            result, ft, note = "PASS", "", ""
        else:
            result = "DROPPED" if f.mode in ("sudden_death", "controller_instability") else "FAIL"
            ft = (start + timedelta(hours=f.fail_h)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            note = rng.choice(NOTES[f.mode])
        counts[result] += 1
        results.append([plan["run_id"], plan["serial"], plan["slot"], plan["test"], start.date().isoformat(), result, ft, note])
        if (k + 1) % 25 == 0:
            print(f"  {k + 1}/{a.runs} test runs simulated", flush=True)
    fa.close()
    fb.close()
    with open(OUT / "test_results.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["run_id", "serial", "slot", "test", "start_date", "result", "failure_time", "failure_reason"])
        w.writerows(results)
    sizes = {p.name: f"{p.stat().st_size / 1e6:.1f} MB" for p in sorted(OUT.glob("*"))}
    print(f"\nSimulated {a.runs} test runs ({counts['PASS']} passed, {counts['FAIL']} failed, {counts['DROPPED']} dropped), "
          f"{n_rows:,} SMART samples in {time.time() - t0:.0f} s")
    for k, v in sizes.items():
        print(f"  data/history/{k:<24} {v}")
    print("\nUpload all three files in Stage 1, step 2 (Provide data).")


if __name__ == "__main__":
    main()
