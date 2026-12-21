"""Stage 1 without clicking: onboard the mock drives through the HealthSentinel API.

Does exactly what the presenter does in the UI, step by step, and prints what happens:
  1. Health parameters   create a project from the NVMe SSD template and confirm the defaults
  2. Provide data        upload data/history/* and confirm the column mapping
  3. Label runs          outcomes come from test_results.csv; show the counts
  4. Train model         start training and follow progress
  5. Go live             put the new model in service

Use it to rehearse, or as Plan B if something goes wrong during a live demo.

  python tools/onboard_via_api.py [--name "Mock NVMe qualification lab"] [--epochs 10]
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.common import DATA, Api, ApiError, check_server, color, save_project  # noqa: E402

HISTORY = DATA / "history"


def wait(api: Api, path: str, key: str, done: set, label: str, timeout: float = 1800):
    t0, last = time.time(), None
    while time.time() - t0 < timeout:
        r = api.get(path)
        msg = r.get("stage") or r[key]
        if msg != last:
            print(f"    {label}: {msg}", flush=True)
            last = msg
        if r[key] in done:
            return r
        time.sleep(2)
    sys.exit(f"Timed out waiting for {label}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", default="Mock NVMe qualification lab")
    ap.add_argument("--epochs", type=int, default=10)
    a = ap.parse_args(argv)
    files = [HISTORY / n for n in ("rackA_nvme_cli.jsonl", "rackB_labview.csv", "test_results.csv")]
    if not all(f.exists() for f in files):
        sys.exit("No history data yet. Run tools/generate_history.py first (scripts\\1_generate_history.ps1).")
    api = Api(timeout=600)
    check_server(api)

    print(color("Step 1  Health parameters", "1"))
    p = api.post("/projects", {"display_name": a.name, "template": "nvme-smart",
                               "description": "MockNV5 drives in the demo lab (simulated NVMe SSDs)"})
    pid = p["name"]
    print(f"    created project '{a.name}' (id {pid}) from the NVMe SSD template: {p['n_metrics']} SMART parameters, {p['n_rules']} rules")
    p = api.put(f"/profiles/{pid}", {"spec": p["spec"]})
    print(f"    defaults confirmed: warn {p['spec']['prediction']['horizon_hours']:.0f} h ahead, "
          f"{p['spec']['prediction']['expected_interval_s'] / 60:.0f}-minute sampling")
    save_project(pid)

    print(color("Step 2  Provide data", "1"))
    print("    uploading " + ", ".join(f"{f.name} ({f.stat().st_size / 1e6:.0f} MB)" for f in files), flush=True)
    ds = api.upload("/datasets", {"profile": pid, "name": "Lab history: racks A and B"}, [("files", f) for f in files])
    d = wait(api, f"/datasets/{ds['id']}", "status", {"mapping_review", "error"}, "reading files")
    if d["status"] == "error":
        sys.exit(d["error"])
    for f in d["files"]:
        if f.get("kind") == "telemetry":
            m = d["mapping"][f["name"]]
            mapped = sum(1 for v in m.values() if v["target"])
            ignored = [c for c, v in m.items() if not v["target"]]
            print(f"    {f['name']}: {mapped} columns mapped, ignored: {', '.join(ignored) or 'none'}")
        else:
            print(f"    {f['name']}: recognised as the outcomes file")
    api.post(f"/datasets/{ds['id']}/confirm", {"mapping": {}})
    d = wait(api, f"/datasets/{ds['id']}", "status", {"ready", "error"}, "cleaning")
    if d["status"] == "error":
        sys.exit(d["error"])
    q = d["quality_report"]
    print(f"    {q['rows_in']:,} raw rows -> {q['rows_out']:,} clean samples in {q['runs']} runs; "
          f"{q.get('duplicates_removed', 0)} duplicates removed; conversions: {len(q.get('conversions', []))}")

    print(color("Step 3  Label runs", "1"))
    oc = d["outcomes"]
    print(f"    {oc.get('failed', 0)} failed and {oc.get('passed', 0)} passed runs, labeled from test_results.csv")

    print(color("Step 4  Train model", "1"))
    try:
        job = api.post("/training-jobs", {"profile": pid, "dataset_ids": [ds["id"]], "params": {"epochs": a.epochs}})
    except ApiError as e:
        sys.exit(f"Could not start training: {e}")
    j = wait(api, f"/training-jobs/{job['id']}", "status", {"succeeded", "failed"}, "training")
    if j["status"] == "failed":
        sys.exit(j["error"])
    m = api.get(f"/models/{j['model_version_id']}")
    rl = m["metrics"]["run_level"]
    print(f"    held-out DUTs: {rl['detected']}/{rl['failed_runs']} failures warned in time "
          f"(median {rl['median_lead_time_h']:.1f} h ahead), {rl['false_alarms']}/{rl['passed_runs']} healthy runs with a false alarm")

    print(color("Step 5  Go live", "1"))
    api.post(f"/models/{m['id']}/activate")
    print(f"    model v{m['version']} is in service. Project '{pid}' now appears in Stage 2.")
    print(color(f"\nDone. Next: run the live test (scripts\\3_run_live_test.ps1). Project id: {pid}", "32;1"))


if __name__ == "__main__":
    main()
