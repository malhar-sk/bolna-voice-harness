"""Tiny Bolna REST client. The API key is read from a private file outside the repo and never logged."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.bolna.ai"
KEY_FILE = Path(os.environ.get("BOLNA_KEY_FILE", Path.home() / ".config" / "bolna-harness" / "api_key"))


def api_key() -> str:
    if os.environ.get("BOLNA_API_KEY"):
        return os.environ["BOLNA_API_KEY"].strip()
    if not KEY_FILE.exists():
        raise SystemExit(f"No API key: run `bash scripts/save_key.sh` (writes {KEY_FILE}) or set BOLNA_API_KEY.")
    return KEY_FILE.read_text(encoding="utf-8").strip()


class BolnaError(RuntimeError):
    def __init__(self, status: int, body: str, url: str):
        super().__init__(f"HTTP {status} from {url}: {body[:500]}")
        self.status, self.body, self.url = status, body, url


def request(method: str, path: str, body: dict | None = None, timeout: float = 30) -> tuple[int, dict]:
    url = path if path.startswith("http") else API + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {api_key()}", "Content-Type": "application/json",
        "User-Agent": "bolna-voice-harness/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode() or "{}"
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raise BolnaError(e.code, e.read().decode(errors="replace"), url) from None


def get_execution(run_id: str) -> dict:
    return request("GET", f"/executions/{run_id}")[1]


def get_debug(run_id: str) -> dict:
    return request("GET", f"/executions/{run_id}/debug")[1]


def mint_session(agent_id: str, user_data: dict | None = None, language: str | None = None) -> tuple[int, dict]:
    """POST /web-call/session. `language` sets agent_data.language: the language the call starts in
    (documented on the Web Call SDK page; the only agent_data key the API accepts)."""
    body: dict = {"agent_id": agent_id}
    if user_data:
        body["user_data"] = user_data
    if language:
        body["agent_data"] = {"language": language}
    try:
        return request("POST", "/web-call/session", body)
    except BolnaError as e:
        try:
            return e.status, json.loads(e.body)
        except ValueError:
            return e.status, {"error": e.body[:500]}
