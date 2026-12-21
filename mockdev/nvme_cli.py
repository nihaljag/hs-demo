"""A fake `nvme` command for the mock drives in the running test rig.

The live test rig publishes every mock drive's state to data/live/devices.json. This tool reads it
the way nvme-cli reads a real controller, so you can show the audience exactly what a drive reports:

  python -m mockdev.nvme_cli list
  python -m mockdev.nvme_cli smart-log /dev/mock3            (human-readable, like nvme-cli)
  python -m mockdev.nvme_cli smart-log /dev/mock3 -o json    (what the rig sends to HealthSentinel)
  python -m mockdev.nvme_cli error-log /dev/mock3
  python -m mockdev.nvme_cli id-ctrl /dev/mock3

A drive that has failed answers like a real dropped drive: "No such device".
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

STATE = Path(__file__).resolve().parents[1] / "data" / "live" / "devices.json"

LABELS = [
    ("critical_warning", "critical_warning", ""), ("temperature", "temperature", "K"),
    ("avail_spare", "available_spare", "%"), ("spare_thresh", "available_spare_threshold", "%"),
    ("percent_used", "percentage_used", "%"), ("data_units_read", "data_units_read", ""),
    ("data_units_written", "data_units_written", ""), ("host_read_commands", "host_read_commands", ""),
    ("host_write_commands", "host_write_commands", ""), ("controller_busy_time", "controller_busy_time", ""),
    ("power_cycles", "power_cycles", ""), ("power_on_hours", "power_on_hours", ""),
    ("unsafe_shutdowns", "unsafe_shutdowns", ""), ("media_errors", "media_errors", ""),
    ("num_err_log_entries", "num_err_log_entries", ""), ("warning_temp_time", "Warning Temperature Time", ""),
    ("critical_comp_time", "Critical Composite Temperature Time", ""),
]


def load() -> dict:
    if not STATE.exists():
        sys.exit("No mock drives are running. Start the live test rig first (scripts\\3_run_live_test.ps1).")
    return json.loads(STATE.read_text(encoding="utf-8"))


def get(devs: dict, dev: str) -> dict:
    d = devs.get(dev)
    if d is None:
        sys.exit(f"{dev}: No such file or directory (known: {', '.join(sorted(devs, key=_num))})")
    if not d["alive"]:
        sys.exit(f"identify failed\nfailed to open {dev}: No such device\n(the drive in {d['slot']} dropped off the bus)")
    return d


def _num(dev: str) -> int:
    return int("".join(c for c in dev if c.isdigit()) or 0)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="nvme (mock)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    for c in ("smart-log", "error-log", "id-ctrl"):
        sp = sub.add_parser(c)
        sp.add_argument("device")
        sp.add_argument("-o", "--output-format", default="normal", choices=["normal", "json"])
    a = ap.parse_args(argv)
    devs = load()

    if a.cmd == "list":
        print(f"{'Node':<12} {'SN':<14} {'Model':<20} {'Slot':<14} {'State':<8} {'Test time'}")
        print("-" * 82)
        for dev in sorted(devs, key=_num):
            d = devs[dev]
            print(f"{dev:<12} {d['id_ctrl']['sn']:<14} {d['id_ctrl']['mn']:<20} {d['slot']:<14} "
                  f"{'live' if d['alive'] else 'GONE':<8} {d['test_hours']:.1f} h ({d['test']})")
        return
    d = get(devs, a.device)
    if a.cmd == "smart-log":
        smart = d["smart_log"]
        if a.output_format == "json":
            print(json.dumps(smart, indent=2))
            return
        print(f"Smart Log for NVME device:{a.device.split('/')[-1]} namespace-id:ffffffff")
        for key, label, unit in LABELS:
            v = smart[key]
            if key == "temperature":
                print(f"{label:<37}: {v - 273} °C ({v} K)")
            elif key == "critical_warning":
                print(f"{label:<37}: {v:#x}")
            else:
                print(f"{label:<37}: {v}{unit}")
    elif a.cmd == "error-log":
        el = d["error_log"]
        if a.output_format == "json":
            print(json.dumps(el, indent=2))
            return
        print(f"Error Log Entries for device:{a.device.split('/')[-1]} entries:{len(el['errors'])}")
        for i, e in enumerate(el["errors"]):
            print(f" Entry[{i:2}]  error_count {e['error_count']:<6} sqid {e['sqid']} cmdid {e['cmdid']:<7} "
                  f"status {e['status_field']} ({e['status']})  lba {e['lba']}")
    elif a.cmd == "id-ctrl":
        print(json.dumps(d["id_ctrl"], indent=2) if a.output_format == "json" else
              "\n".join(f"{k:<8}: {v}" for k, v in d["id_ctrl"].items()))


if __name__ == "__main__":
    main()
