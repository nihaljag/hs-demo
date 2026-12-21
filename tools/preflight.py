"""Pre-demo check: server reachable, API key valid, data generated, which projects are live."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.common import DATA, Api, ApiError, color  # noqa: E402

OK, BAD, WARN = color("OK  ", "32"), color("FAIL", "31"), color("NOTE", "33")


def main():
    ok = True
    api = Api(timeout=10)
    print(f"Server        {api.url}")
    try:
        sysinfo = api.get("/system")
        print(f"{OK} server is up (database {sysinfo['database']})")
        llm = sysinfo["llm"]
        print(f"{OK if llm['enabled'] else WARN} LLM escalation judge: "
              f"{(llm['model'] + ' at ' + str(llm['endpoint'])) if llm['enabled'] else 'not configured, rules decide (start the server with -MockLLM or set HS_LLM_*)'}")
    except ApiError as e:
        ok = False
        print(f"{BAD} {'API key rejected: put HS_API_KEY from the platform .env into config.json' if e.status == 401 else e}")
        sys.exit(1)
    hist = DATA / "history"
    files = ["rackA_nvme_cli.jsonl", "rackB_labview.csv", "test_results.csv"]
    if all((hist / f).exists() for f in files):
        print(f"{OK} history data generated: " + ", ".join(f"{f} ({(hist / f).stat().st_size / 1e6:.0f} MB)" for f in files))
    else:
        ok = False
        print(f"{BAD} history data missing: run scripts\\1_generate_history.ps1")
    projects = api.get("/profiles")
    live = [p for p in projects if p["onboarding"]["onboarded"]]
    setup = [p for p in projects if not p["onboarding"]["onboarded"]]
    print(f"{OK if live else WARN} live projects (Stage 2): {', '.join(p['name'] for p in live) or 'none yet'}")
    if setup:
        print(f"{WARN} projects still in Stage 1: {', '.join(p['name'] + ' (next: ' + p['onboarding']['current_step'] + ')' for p in setup)}")
    print(color("\nReady." if ok else "\nFix the items marked FAIL.", "32;1" if ok else "31;1"))


if __name__ == "__main__":
    main()
