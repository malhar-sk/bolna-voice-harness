"""Local backend for the web call page (127.0.0.1 only).

  GET  /                    web/index.html
  GET  /audio/<file>.wav    caller audio
  GET  /scenario/<id>       scenario spec as JSON
  POST /api/bolna-session   mints a Bolna web-call session; the API key stays here, never in the browser

The mint response holds short-lived SIP/TURN credentials; they are passed to the page and never written to disk.
"""
from __future__ import annotations

import json
import threading
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from harness import bolna
from harness.scenarios import BY_ID

ROOT = Path(__file__).resolve().parent.parent
WEB, AUDIO = ROOT / "web", ROOT / "audio"


class Handler(BaseHTTPRequestHandler):
    agent_id = ""
    start_lang = None  # None: the agent's own start language; "caller": start in the scenario's language
    mints: list[dict] = []  # status + run_id per mint, for the run log

    def log_message(self, *_):  # keep stdout quiet
        pass

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode(), "application/json")

    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/":
            return self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        if p.startswith("/audio/"):
            f = AUDIO / Path(p).name
            return self._send(200, f.read_bytes(), "audio/wav") if f.exists() else self._json(404, {"error": "no file"})
        if p.startswith("/scenario/"):
            s = BY_ID.get(Path(p).name)
            return self._json(200, asdict(s)) if s else self._json(404, {"error": "no scenario"})
        self._json(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/api/bolna-session":
            return self._json(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        ud = body.get("user_data") or {}
        sc = BY_ID.get(ud.get("harness_scenario", ""))
        lang = sc.lang if (self.start_lang == "caller" and sc) else None
        status, resp = bolna.mint_session(self.agent_id, ud, lang)
        Handler.mints.append({"status": status, "run_id": resp.get("run_id"), "start_language": lang,
                              "error": None if status < 300 else resp})
        self._json(status, resp)


def serve(agent_id: str, port: int = 0, start_lang: str | None = None) -> tuple[ThreadingHTTPServer, int]:
    Handler.agent_id, Handler.start_lang = agent_id, start_lang
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]
