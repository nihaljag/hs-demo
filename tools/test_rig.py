"""Live test rig: runs a qualification campaign on mock NVMe drives and streams to HealthSentinel.

What a real test executive would do, on an accelerated clock:
  * every 10 simulated minutes, read each drive's SMART log (`nvme smart-log -o json`) and POST it
    to /api/v1/predict for the onboarded project
  * act on the answer: page an engineer when escalation is requested, run the profile's evidence
    commands while the drive is still alive and attach the logs, and (with --policy act) stop the test
  * drives that fail simply stop answering, exactly like a dropped DUT
  * publish drive state for the fake nvme command (python -m mockdev.nvme_cli ...)

Before going live it back-fills the last few hours of history, as if the rig had already been running.

  python tools/test_rig.py                         # scenario: scenarios/demo.json, ~2.5 minutes
  python tools/test_rig.py --tick-seconds 1.0      # slower, ~4.5 minutes
  python tools/test_rig.py --policy act            # stop tests when HealthSentinel says stop/swap
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mockdev.device import Event, Fault, MockNvmeDrive, Workload  # noqa: E402
from tools.common import DATA, ROOT, Api, ApiError, check_server, color, resolve_project  # noqa: E402

LIVE = DATA / "live"
LEVEL_COLOR = {"ok": "32", "watch": "33", "warning": "35", "critical": "31;1"}
RANK = {"ok": 0, "watch": 1, "warning": 2, "critical": 3}


class Dut:
    def __init__(self, i: int, spec: dict, scenario_seed: int, backfill_h: float):
        self.dev = f"/dev/mock{i}"
        self.slot, self.serial, self.test = spec["slot"], spec["serial"], spec["test"]
        self.story = spec.get("story", "")
        pre = spec["in_test_hours"]                          # device test time at live t=0
        f = spec.get("fault")
        self.fault = Fault(f["mode"], pre + f["onset_h"], pre + f["fail_h"], f.get("severity", 1.0)) if f else None
        self.fail_at_live_h = f["fail_h"] if f else None
        events = [Event(e["kind"], pre + e["start_h"], e["duration_h"], e["magnitude"]) for e in spec.get("events", [])]
        self.drive = MockNvmeDrive(self.serial, scenario_seed + i * 101, age_hours=spec.get("age_hours", 0),
                                   pct_used=spec.get("pct_used"), fault=self.fault, events=events)
        self.workload = Workload.for_test(self.test, self.drive.rng)
        self.pre_h, self.backfill_h = pre, backfill_h
        self.level, self.p, self.action, self.by = "ok", None, "-", ""
        self.live_id = None
        self.first = {}                  # level -> live hour first reached
        self.escalated_at = None
        self.evidence = False
        self.stopped_at = None
        self.dropped_at = None

    @property
    def reporting(self) -> bool:
        return self.drive.alive and self.stopped_at is None


def warm_up(d: Dut, dt_h: float) -> list[dict]:
    """Run the drive silently up to the back-fill window, then collect back-fill samples."""
    t_silent = d.pre_h - d.backfill_h
    while d.drive.s.t_h + dt_h <= t_silent:
        d.drive.tick(dt_h, d.workload)
    out = []
    while d.drive.s.t_h + dt_h <= d.pre_h + 1e-9:
        d.drive.tick(dt_h, d.workload)
        out.append(d.drive.smart_log())
    return out


def publish(duts: list[Dut], live_h: float) -> None:
    devs = {}
    for d in duts:
        devs[d.dev] = {"slot": d.slot, "alive": d.drive.alive, "test": d.test, "test_hours": d.drive.s.t_h,
                       "live_hours": live_h, "smart_log": d.drive.smart_log(), "error_log": d.drive.error_log(),
                       "id_ctrl": d.drive.id_ctrl()}
    tmp = LIVE / "devices.json.tmp"
    tmp.write_text(json.dumps(devs), encoding="utf-8")
    os.replace(tmp, LIVE / "devices.json")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", default=str(ROOT / "scenarios" / "demo.json"))
    ap.add_argument("--project", help="onboarded project id (default: data/project.json or the only live project)")
    ap.add_argument("--tick-seconds", type=float, default=0.5, help="real seconds per 10-minute SMART poll")
    ap.add_argument("--policy", choices=["observe", "act"], default="observe",
                    help="observe: keep failing drives running to prove the prediction; act: stop tests on stop/swap")
    ap.add_argument("--keep-old-sessions", action="store_true", help="don't close sessions from earlier rig runs")
    ap.add_argument("--close-sessions", action="store_true",
                    help="at the end, record true outcomes (feeds 'Learn from monitored DUTs')")
    ap.add_argument("--plain", action="store_true", help="scrolling log instead of a refreshing console")
    ap.add_argument("--seed", type=int, default=4242, help="randomness of the drives (same seed = same demo)")
    a = ap.parse_args(argv)
    if os.name == "nt":
        os.system("")                                        # enable ANSI colours in Windows consoles

    sc = json.loads(Path(a.scenario).read_text(encoding="utf-8"))
    api = Api(timeout=120)
    check_server(api)
    project = resolve_project(api, a.project)
    prof = api.get(f"/profiles/{project}")
    horizon = prof["spec"]["prediction"]["horizon_hours"]
    dt_h = sc["tick_minutes"] / 60
    run_tag = "demo-" + datetime.now().strftime("%Y%m%d-%H%M%S")
    LIVE.mkdir(parents=True, exist_ok=True)
    events_log = open(LIVE / "rig_events.log", "a", encoding="utf-8")
    events: list[str] = []
    live_h = 0.0

    def event(msg: str, c: str | None = None):
        line = f"[t+{live_h:5.1f} h] {msg}"
        events.append(color(line, c) if c else line)
        events_log.write(line + "\n")
        events_log.flush()
        if a.plain:
            print(events[-1], flush=True)

    print(color(f"HealthSentinel demo rig: {sc['name']}", "1"))
    print(f"Project: {project} ({prof['display_name']}), server {api.url}, run tag {run_tag}")

    if not a.keep_old_sessions:
        old = [d for d in api.get(f"/devices?status=all&profile={project}")
               if d["status"] != "closed" and d["run_tag"].startswith("demo-")]
        for d in old:
            api.post(f"/devices/{d['id']}/close", {"outcome": "unknown", "note": "superseded by a new demo run"})
        if old:
            print(f"Closed {len(old)} session(s) from an earlier rig run.")

    duts = [Dut(i, s, a.seed, sc["backfill_hours"]) for i, s in enumerate(sc["drives"])]
    t_live0 = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=sc["duration_hours"])
    print(f"Back-filling the last {sc['backfill_hours']} h of SMART history for {len(duts)} drives...", flush=True)
    for d in duts:
        samples = warm_up(d, dt_h)
        n = len(samples)
        body = {"samples": [{"project": project, "device_id": d.serial, "run_tag": run_tag, "station": d.slot,
                             "test_type": d.test, "metrics": s,
                             "timestamp": (t_live0 - timedelta(hours=dt_h * (n - 1 - k))).isoformat()}
                            for k, s in enumerate(samples)]}
        res = api.post("/predict/batch", body)["results"][-1]
        if "error" in res:
            sys.exit(f"Prediction API refused the sample: {res['error']}")
        d.live_id, d.level = res["live_device_id"], res["risk_level"]
        d.p = (res.get("prediction") or {}).get("failure_probability")
    publish(duts, 0.0)
    print(color("Rig is live. Open the Live fleet page now.", "32;1") + "  (Ctrl+C to stop)\n", flush=True)
    time.sleep(1.5)

    n_ticks = int(sc["duration_hours"] / dt_h)
    next_t = time.monotonic()
    try:
        for k in range(1, n_ticks + 1):
            live_h = k * dt_h
            ts = (t_live0 + timedelta(hours=live_h)).isoformat()
            for d in duts:
                if not d.reporting:
                    continue
                d.drive.tick(dt_h, d.workload)
                if not d.drive.alive:
                    d.dropped_at = live_h
                    event(f"{d.slot} {d.serial} DROPPED: no response on the bus. HealthSentinel already holds its pre-failure telemetry.", "31;1")
                    continue
                try:
                    res = api.post("/predict", {"project": project, "device_id": d.serial, "run_tag": run_tag,
                                                "station": d.slot, "test_type": d.test, "timestamp": ts,
                                                "metrics": d.drive.smart_log()})
                except ApiError as e:
                    event(f"{d.slot} predict failed: {e}", "31")
                    continue
                handle(d, res, live_h, api, event, a.policy)
            publish(duts, live_h)
            if not a.plain and (k % 2 == 0 or k == n_ticks):
                render(sc, project, duts, live_h, events, horizon)
            next_t += a.tick_seconds
            time.sleep(max(0.0, next_t - time.monotonic()))
    except KeyboardInterrupt:
        print("\nStopped by user.")
    finally:
        publish(duts, live_h)
    report(duts, horizon, a.policy)
    if a.close_sessions:
        for d in duts:
            outcome = "failed" if d.dropped_at is not None or d.fault else "passed"
            api.post(f"/devices/{d.live_id}/close", {"outcome": outcome, "note": d.story or "demo rig"})
        print("Recorded true outcomes for all sessions. Retrain from Stage 1, step 2: 'Create dataset from closed sessions'.")


def handle(d: Dut, res: dict, live_h: float, api: Api, event, policy: str) -> None:
    lvl = res["risk_level"]
    dec = res.get("decision") or {}
    d.p = (res.get("prediction") or {}).get("failure_probability")
    d.action, d.by = dec.get("action") or "-", dec.get("decided_by") or ""
    if lvl != d.level:
        if RANK[lvl] > RANK[d.level] and lvl not in d.first:
            d.first[lvl] = live_h
        event(f"{d.slot} {d.serial} risk {d.level.upper()} -> {lvl.upper()} (P(fail)={d.p:.0%}, action {d.action}, by {d.by})",
              LEVEL_COLOR[lvl])
        d.level = lvl
    if dec.get("escalate_to_human") and d.escalated_at is None:
        d.escalated_at = live_h
        event(f"PAGE: engineer paged for {d.slot} {d.serial}: {dec.get('reason', '')[:110]}", "35;1")
    if res.get("evidence_actions") and not d.evidence:
        d.evidence = True
        el = json.dumps(d.drive.error_log(64), indent=1).encode()
        tl = d.drive.telemetry_blob()
        for name, blob in ((f"{d.serial}_error_log.json", el), (f"{d.serial}_telemetry.bin", tl)):
            p = LIVE / name
            p.write_bytes(blob)
            try:
                api.upload(f"/devices/{d.live_id}/evidence", {}, [("file", p)])
            except ApiError as e:
                event(f"{d.slot} evidence upload failed: {e}", "31")
        event(f"{d.slot} {d.serial} evidence captured while alive: nvme error-log + telemetry-log attached", "36")
    if policy == "act" and dec.get("action") in ("stop", "swap") and d.stopped_at is None:
        d.stopped_at = live_h
        event(f"{d.slot} {d.serial} test STOPPED by the rig on HealthSentinel's '{dec['action']}' recommendation", "33;1")


def render(sc, project, duts, live_h, events, horizon):
    out = ["\033[H\033[J", color(f"{sc['name']}  |  project {project}  |  simulated test time +{live_h:.1f} h", "1"), ""]
    out.append(f"{'Slot':<13} {'Drive':<9} {'Test':<15} {'Temp':>5} {'Spare':>5} {'Media':>6} {'ErrLog':>7} "
               f"{'P(fail ' + str(int(horizon)) + 'h)':>12}  {'Risk':<9} {'Decision'}")
    out.append("-" * 96)
    for d in duts:
        sm = d.drive.smart_log()
        if d.dropped_at is not None:
            risk, dec = color("DROPPED", "31;1"), f"gone at +{d.dropped_at:.1f} h"
        elif d.stopped_at is not None:
            risk, dec = color("STOPPED", "33"), f"stopped at +{d.stopped_at:.1f} h"
        else:
            risk = color(f"{d.level.upper():<9}", LEVEL_COLOR[d.level])
            dec = f"{d.action}{' (' + d.by + ')' if d.by else ''}"
        p = "-" if d.p is None else f"{d.p:.0%}"
        out.append(f"{d.slot:<13} {d.serial:<9} {d.test:<15} {sm['temperature'] - 273:>4}C {sm['avail_spare']:>4}% "
                   f"{sm['media_errors']:>6} {sm['num_err_log_entries']:>7} {p:>12}  {risk:<9} {dec}")
    out += ["", color("Events", "1")] + events[-9:]
    print("\n".join(out), flush=True)


def report(duts, horizon, policy):
    rows = ["", color("Prediction scorecard", "1"),
            f"{'Slot':<13} {'Drive':<9} {'What happened':<62} {'First warning':>13} {'Failed':>8} {'Lead':>7}"]
    md = ["# Demo rig scorecard", "", "| Slot | Drive | What happened | First warning | Failed | Lead time |", "|---|---|---|---|---|---|"]
    for d in duts:
        warn = d.first.get("warning", d.first.get("critical"))
        fail = d.dropped_at
        if d.fault:
            what = d.story or d.fault.mode
            lead = f"{fail - warn:.1f} h" if (warn is not None and fail is not None) else ("missed" if fail is not None else "-")
        else:
            what = d.story or "healthy"
            lead = "false alarm" if d.escalated_at is not None else "no alarm (correct)"
        w = f"+{warn:.1f} h" if warn is not None else "-"
        f = f"+{fail:.1f} h" if fail is not None else ("stopped" if d.stopped_at else "-")
        rows.append(f"{d.slot:<13} {d.serial:<9} {what[:62]:<62} {w:>13} {f:>8} {lead:>7}")
        md.append(f"| {d.slot} | {d.serial} | {what} | {w} | {f} | {lead} |")
    print("\n".join(rows))
    if policy == "observe":
        print("\n(policy 'observe': failing drives were left running so the prediction can be checked against the real failure)")
    (LIVE / "scorecard.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"Scorecard saved to {LIVE / 'scorecard.md'}")


if __name__ == "__main__":
    main()
