"""Shared helpers: configuration and a tiny HealthSentinel API client (standard library only)."""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CONFIG = ROOT / "config.json"
PROJECT_FILE = DATA / "project.json"


def _platform_env_key() -> str | None:
    """Read HS_API_KEY from the platform's .env (sibling folder project-hs) if it is there."""
    for p in (ROOT.parent / "project-hs" / ".env", ROOT.parent / "project-hs" / "backend" / ".env"):
        if p.exists():
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("HS_API_KEY=") and line.split("=", 1)[1].strip():
                    return line.split("=", 1)[1].strip()
    return None


def settings() -> dict:
    cfg = {"api_url": "http://localhost:8000", "api_key": None}
    if CONFIG.exists():
        cfg.update({k: v for k, v in json.loads(CONFIG.read_text(encoding="utf-8")).items() if v})
    cfg["api_url"] = os.environ.get("HS_URL", cfg["api_url"]).rstrip("/")
    cfg["api_key"] = os.environ.get("HS_API_KEY") or cfg.get("api_key") or _platform_env_key() or "hs-dev-key"
    return cfg


class ApiError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"HTTP {status}: {detail}")
        self.status, self.detail = status, detail


class Api:
    def __init__(self, url: str | None = None, key: str | None = None, timeout: float = 60):
        s = settings()
        self.url = (url or s["api_url"]).rstrip("/")
        self.key = key or s["api_key"]
        self.timeout = timeout

    def _req(self, method: str, path: str, body: bytes | None = None, ctype: str | None = None):
        req = urllib.request.Request(f"{self.url}/api/v1{path}", data=body, method=method)
        req.add_header("X-API-Key", self.key)
        if ctype:
            req.add_header("Content-Type", ctype)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw and r.headers.get("Content-Type", "").startswith("application/json") else raw
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read()).get("detail")
            except Exception:
                detail = e.reason
            raise ApiError(e.code, str(detail)) from None
        except urllib.error.URLError as e:
            raise ApiError(0, f"cannot reach HealthSentinel at {self.url} ({e.reason}). Is the server running?") from None

    def get(self, path: str):
        return self._req("GET", path)

    def post(self, path: str, data=None):
        return self._req("POST", path, json.dumps(data or {}).encode(), "application/json")

    def put(self, path: str, data):
        return self._req("PUT", path, json.dumps(data).encode(), "application/json")

    def upload(self, path: str, fields: dict[str, str], files: list[tuple[str, Path]]):
        boundary = uuid.uuid4().hex
        parts = []
        for k, v in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        for field, p in files:
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{p.name}"\r\n'
                         f"Content-Type: application/octet-stream\r\n\r\n".encode() + p.read_bytes() + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        return self._req("POST", path, b"".join(parts), f"multipart/form-data; boundary={boundary}")


def check_server(api: Api) -> None:
    try:
        api.get("/profiles")
    except ApiError as e:
        if e.status == 401:
            sys.exit(f"API key rejected by {api.url}. Put the HS_API_KEY value from the platform's .env into "
                     f"config.json (\"api_key\") or set the HS_API_KEY environment variable.")
        sys.exit(str(e))


def save_project(project_id: str) -> None:
    DATA.mkdir(exist_ok=True)
    PROJECT_FILE.write_text(json.dumps({"project": project_id}, indent=2))


def resolve_project(api: Api, wanted: str | None) -> str:
    """--project, else data/project.json, else the only onboarded project."""
    live = [p["name"] for p in api.get("/profiles?onboarded=true")]
    if wanted:
        if wanted not in live:
            sys.exit(f"Project '{wanted}' is not onboarded (live projects: {', '.join(live) or 'none'}). "
                     "Finish Stage 1 and put a model in service first.")
        return wanted
    if PROJECT_FILE.exists():
        pid = json.loads(PROJECT_FILE.read_text())["project"]
        if pid in live:
            return pid
    if len(live) == 1:
        return live[0]
    if not live:
        sys.exit("No onboarded project yet. Onboard the mock drives first (Stage 1), then run the live test.")
    sys.exit(f"Several projects are live ({', '.join(live)}). Pass --project <id>.")


def color(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if sys.stdout.isatty() or os.environ.get("FORCE_COLOR") else text
