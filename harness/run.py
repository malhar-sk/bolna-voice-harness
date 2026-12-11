"""Run the scripted calls, pull each execution from the Bolna API, score it and write the report.

  python -m harness.run estimate                       # minutes and cost before spending anything
  python -m harness.run calls --agent-id <uuid> --yes  # places the web calls (spends credit)
  python -m harness.run fetch  runs/<stamp>            # pulls execution + debug JSON for each call
  python -m harness.run report runs/<stamp>            # scores and writes runs/<stamp>/REPORT.md (offline)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from harness.scenarios import BY_ID, SCENARIOS

ROOT = Path(__file__).resolve().parent.parent
TERMINAL = {"completed", "call-disconnected", "failed", "error", "stopped", "canceled", "balance-low", "busy", "no-answer"}
# Upper bound per call: the page hard-stops at 100 s. Bolna bills in pulses (e.g. 30 s), a started pulse in full.
MAX_CALL_S, PULSE_S, USD_PER_MIN_HIGH = 100, 30, 0.06


def estimate(ids: list[str]) -> dict:
    pulses = len(ids) * -(-MAX_CALL_S // PULSE_S)
    minutes = pulses * PULSE_S / 60
    return {"calls": len(ids), "max_minutes": minutes, "max_usd": round(minutes * USD_PER_MIN_HIGH, 2)}


def place_calls(agent_id: str, ids: list[str], out: Path, headed: bool = False, start_lang: str | None = None) -> None:
    from playwright.sync_api import sync_playwright

    from harness.backend import Handler, serve
    srv, port = serve(agent_id, start_lang=start_lang)
    (out / "calls").mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        for sid in ids:
            browser = p.chromium.launch(headless=not headed, args=[
                "--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required"])
            page = browser.new_context(permissions=["microphone"]).new_page()
            console = []
            page.on("console", lambda m: console.append(f"{m.type}: {m.text}"))
            page.goto(f"http://127.0.0.1:{port}/?scenario={sid}")
            t = time.time()
            page.click("#start")
            page.wait_for_function("window.__log && window.__log.done", timeout=(MAX_CALL_S + 40) * 1000, polling=500)
            log = page.evaluate("window.__log")
            log.update(scenario=sid, wall_seconds=round(time.time() - t, 1), console=console[-50:],
                       placed_at=datetime.now(timezone.utc).isoformat())
            (out / "calls" / f"{sid}.client.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"{sid}: run_id={log.get('run_id')} {log['wall_seconds']}s "
                  f"events={[e['type'] for e in log['events']][-4:]}", flush=True)
            browser.close()
            time.sleep(3)  # let the concurrency slot free up
    (out / "mints.json").write_text(json.dumps(Handler.mints, indent=1), encoding="utf-8")
    srv.shutdown()


def fetch(out: Path, wait_s: int = 180) -> None:
    from harness import bolna
    raw = out / "raw"
    raw.mkdir(exist_ok=True)
    for f in sorted((out / "calls").glob("*.client.json")):
        log = json.loads(f.read_text(encoding="utf-8"))
        rid, sid = log.get("run_id"), log["scenario"]
        if not rid:
            print(f"{sid}: no run_id, skipped"); continue
        end = time.time() + wait_s
        while True:
            ex = bolna.get_execution(rid)
            if ex.get("status") in TERMINAL or time.time() > end:
                break
            time.sleep(10)
        dbg = {}
        try:
            dbg = bolna.get_debug(rid)
        except bolna.BolnaError as e:
            dbg = {"error": str(e)}
        (raw / f"{sid}.execution.json").write_text(json.dumps(ex, ensure_ascii=False, indent=1), encoding="utf-8")
        (raw / f"{sid}.debug.json").write_text(json.dumps(dbg, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{sid}: status={ex.get('status')} termination={ex.get('termination_reason')} "
              f"duration={ex.get('conversation_duration')} cost={ex.get('total_cost')}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("estimate", "calls"):
        s = sub.add_parser(name)
        s.add_argument("--scenarios", default=",".join(x.id for x in SCENARIOS))
        if name == "calls":
            s.add_argument("--agent-id", required=True)
            s.add_argument("--yes", action="store_true", help="confirm spending credit")
            s.add_argument("--headed", action="store_true")
            s.add_argument("--start-lang", choices=["agent", "caller"], default="agent",
                           help="caller: start each call in the scenario's language (agent_data.language)")
            s.add_argument("--out", default=None)
    for name in ("fetch", "report"):
        sub.add_parser(name).add_argument("run_dir")
    a = ap.parse_args(argv)
    if a.cmd in ("estimate", "calls"):
        ids = [i for i in a.scenarios.split(",") if i]
        bad = [i for i in ids if i not in BY_ID]
        if bad:
            sys.exit(f"unknown scenarios: {bad}")
        est = estimate(ids)
        print(f"{est['calls']} calls, at most {est['max_minutes']:.1f} billed minutes, at most ${est['max_usd']}")
        if a.cmd == "estimate":
            return
        if not a.yes:
            sys.exit("Add --yes to place the calls.")
        out = Path(a.out or ROOT / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S"))
        out.mkdir(parents=True, exist_ok=True)
        (out / "run.json").write_text(json.dumps({"agent_id": a.agent_id, "scenarios": ids,
                                                       "start_lang": a.start_lang, **est}, indent=1))
        place_calls(a.agent_id, ids, out, a.headed, None if a.start_lang == "agent" else "caller")
        print(f"calls saved in {out}; next: python -m harness.run fetch {out}")
    elif a.cmd == "fetch":
        fetch(Path(a.run_dir))
    else:
        from harness.report import write_report
        print(write_report(Path(a.run_dir)))


if __name__ == "__main__":
    main()
