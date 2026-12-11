"""Turn scored calls into findings and a short root-cause style report (REPORT.md) plus a SQLite file.

Each finding answers: what happened, which component most likely caused it, the evidence, how to reproduce.
Component attribution is rule-based and says why; it is a starting point for an analyst, not a verdict.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from harness.scenarios import BY_ID
from harness.score import SEGMENT_COMPONENT, SEGMENTS, WER_FLAG, CallScore, percentile, score_call

LATENCY_FLAG_MS = 1500  # caller end-of-speech to agent speech, server side
LANG_NAME = {"en": "English", "hi": "Hindi", "mr": "Marathi", "unknown": "no clear language"}


@dataclass
class Finding:
    severity: str  # "high" | "medium" | "low"
    title: str
    component: str
    why_component: str
    evidence: list[str]
    reproduce: str
    scenarios: list[str]


def _q(text: str, n: int = 140) -> str:
    text = " ".join((text or "").split())
    return f"“{text[:n]}{'…' if len(text) > n else ''}”"


def _repro(ids: list[str]) -> str:
    return f"`python -m harness.run calls --agent-id <id> --scenarios {','.join(ids)} --yes`, then `fetch` and `report`"


def findings(scores: list[CallScore]) -> list[Finding]:
    out: list[Finding] = []
    by = {s.scenario: s for s in scores}
    # 1. Calls that failed outright
    for s in scores:
        if s.errors or (s.status and s.status not in ("completed", "call-disconnected")):
            out.append(Finding("high", f"{s.scenario}: call did not complete normally (status {s.status})",
                               "telephony / platform (session, WebRTC)",
                               "the failure is before or outside the speech pipeline: session mint, connect or execution status",
                               [f"status={s.status}, termination_reason={s.termination_reason}"] +
                               [json.dumps(e, ensure_ascii=False)[:200] for e in s.errors], _repro([s.scenario]), [s.scenario]))
    # 2. Transcription: wrong language heard, or high WER
    for s in scores:
        if s.wer is None or s.kind == "silence":
            continue
        if s.user_lang_heard not in (s.lang, "unknown") and s.lang != "en":
            out.append(Finding("high", f"{s.scenario}: {LANG_NAME[s.lang]} speech was transcribed as {LANG_NAME[s.user_lang_heard]}",
                               "ASR (language setting)",
                               "the transcript itself is in the wrong language, so the LLM never saw what was said",
                               [f"said: {_q(s.script)}", f"heard: {_q(s.heard)}", f"WER {s.wer:.2f}, CER {s.cer:.2f}"],
                               _repro([s.scenario]), [s.scenario]))
        elif s.wer > WER_FLAG:
            clean = by.get(s.scenario.replace("_noisy", "_clean")) if s.noisy else None
            why = ("same speech scored WER {:.2f} without noise, so noise robustness is the difference".format(clean.wer)
                   if clean and clean.wer is not None else "transcript differs from the script beyond spelling/number variants")
            out.append(Finding("medium" if s.wer < 0.5 else "high",
                               f"{s.scenario}: transcript misses what was said (WER {s.wer:.2f})", "ASR", why,
                               [f"said: {_q(s.script)}", f"heard: {_q(s.heard)}", f"WER {s.wer:.2f}, CER {s.cer:.2f}"],
                               _repro([s.scenario]), [s.scenario]))
    # 3. Reply language
    for s in scores:
        if s.reply_lang_ok is not None and s.reply_lang_ok < 1.0 and s.kind != "silence":
            asr_ok = s.user_lang_heard in (s.lang, "unknown")
            wrong = [(t, l) for t, l in s.agent_replies if l != s.lang]
            out.append(Finding("high" if s.reply_lang_ok == 0 else "medium",
                               f"{s.scenario}: agent replied in {LANG_NAME[wrong[0][1]]} to a {LANG_NAME[s.lang]} caller",
                               "LLM (prompt / language config)" if asr_ok else "ASR, then LLM",
                               "the caller's words reached the LLM in the right language, so the reply language was the LLM's choice"
                               if asr_ok else "the transcript was already in the wrong language",
                               [f"caller heard as: {_q(s.heard)}"] + [f"agent ({l}): {_q(t)}" for t, l in wrong[:2]] +
                               [f"{int(s.reply_lang_ok * 100)}% of replies in {LANG_NAME[s.lang]}"], _repro([s.scenario]), [s.scenario]))
    # 4. Latency
    turns = [(s.scenario, t) for s in scores for t in s.server_latency if t["total_ms"] is not None]
    slow = [(sid, t) for sid, t in turns if t["total_ms"] > LATENCY_FLAG_MS]
    if slow:
        seg_tot = {k: sum(t[k] for _, t in slow) for k in SEGMENTS}
        top = max(seg_tot, key=seg_tot.get)
        out.append(Finding("medium", f"{len(slow)} of {len(turns)} agent turns took over {LATENCY_FLAG_MS} ms to start speaking",
                           SEGMENT_COMPONENT[top],
                           f"in the slow turns, `{top}` is the largest share of the delay ({seg_tot[top] / sum(seg_tot.values()):.0%})",
                           [f"{sid} turn {t['turn_id']}: total {t['total_ms']:.0f} ms = " +
                            " + ".join(f"{k.replace('_ms', '')} {t[k]:.0f}" for k in SEGMENTS) for sid, t in slow[:4]],
                           _repro(sorted({sid for sid, _ in slow})), sorted({sid for sid, _ in slow})))
    # 5. Edge cases
    s = next((x for x in scores if x.kind == "silence"), None)
    if s and s.status:
        if not s.agent_spoke_after_greeting:
            out.append(Finding("low", "silent caller: the agent never re-prompted", "agent config (silence handling)",
                               "no agent message after the greeting while the caller was silent",
                               [f"call ended by {s.end_reason_client or 'harness stop'}; termination_reason={s.termination_reason}; "
                                f"duration {s.duration_s}s"], _repro([s.scenario]), [s.scenario]))
    s = next((x for x in scores if x.kind == "interrupt"), None)
    if s and s.status:
        barge = next((c for c in s.client_latency if c["index"] == 1), None)
        if barge and not barge["agent_speaking_at_start"]:
            out.append(Finding("low", "interrupt test did not interrupt: the agent had already stopped", "harness / test design",
                               "the barge-in clip started while the agent was quiet, so this call says nothing about barge-in",
                               ["agent_speaking_at_start=false for the barge-in turn"], _repro([s.scenario]), [s.scenario]))
        elif s.interrupted_flag is False:
            out.append(Finding("medium", "caller interrupted, but Bolna did not mark any turn as interrupted",
                               "ASR / VAD (barge-in detection)",
                               "the caller spoke over the agent (seen client-side) and the structured transcript has no interrupted=true row",
                               [f"agent replies: {[_q(t, 80) for t, _ in s.agent_replies]}"], _repro([s.scenario]), [s.scenario]))
    return out


def load(run_dir: Path) -> list[CallScore]:
    scores = []
    for f in sorted((run_dir / "calls").glob("*.client.json")):
        client = json.loads(f.read_text(encoding="utf-8"))
        sid = client["scenario"]
        ex_f, dbg_f = run_dir / "raw" / f"{sid}.execution.json", run_dir / "raw" / f"{sid}.debug.json"
        ex = json.loads(ex_f.read_text(encoding="utf-8")) if ex_f.exists() else {}
        dbg = json.loads(dbg_f.read_text(encoding="utf-8")) if dbg_f.exists() else {}
        scores.append(score_call(BY_ID[sid], client, ex, dbg))
    return scores


def to_sqlite(scores: list[CallScore], path: Path) -> None:
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.executescript("""
      CREATE TABLE calls(scenario TEXT PRIMARY KEY, kind TEXT, lang TEXT, noisy INT, run_id TEXT, status TEXT,
        termination_reason TEXT, duration_s REAL, cost REAL, wer REAL, cer REAL, user_lang_heard TEXT, reply_lang_ok REAL);
      CREATE TABLE turns(scenario TEXT, turn_id INT, asr_end_to_user_end_ms REAL, llm_start_to_asr_end_ms REAL,
        tts_start_to_llm_start_ms REAL, agent_speech_to_tts_start_ms REAL, llm_duration_ms REAL, total_ms REAL);
      CREATE TABLE messages(scenario TEXT, seq INT, role TEXT, lang TEXT, text TEXT);""")
    for s in scores:
        db.execute("INSERT INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (s.scenario, s.kind, s.lang, int(s.noisy), s.run_id, s.status, s.termination_reason, s.duration_s,
                    s.cost, s.wer, s.cer, s.user_lang_heard, s.reply_lang_ok))
        for t in s.server_latency:
            db.execute("INSERT INTO turns VALUES (?,?,?,?,?,?,?,?)", (s.scenario, t["turn_id"], *(t[k] for k in SEGMENTS),
                                                                    t["llm_duration_ms"], t["total_ms"]))
        for i, (text, lang) in enumerate(s.agent_replies):
            db.execute("INSERT INTO messages VALUES (?,?,?,?,?)", (s.scenario, i, "agent", lang, text))
    db.commit(); db.close()


def _fmt(x, f="{:.2f}"):
    return "–" if x is None else f.format(x)


def render(scores: list[CallScore], fs: list[Finding], run_dir: Path) -> str:
    srv = [t["total_ms"] for s in scores for t in s.server_latency if t["total_ms"] is not None]
    cli = [c["latency_ms"] for s in scores for c in s.client_latency if c["latency_ms"] is not None]
    cost = sum(s.cost or 0 for s in scores)
    L = [f"# Run report: {run_dir.name}", "",
         f"{len(scores)} scripted web calls to one Bolna agent. Caller audio is synthetic speech (edge-tts); "
         "noisy calls add pink noise at 10 dB SNR. Small sample: read numbers as indications, not benchmarks.", "",
         "## Summary", "",
         f"- Findings: {len(fs)} ({sum(f.severity == 'high' for f in fs)} high, {sum(f.severity == 'medium' for f in fs)} medium, "
         f"{sum(f.severity == 'low' for f in fs)} low)",
         f"- Server-side turn latency (caller end-of-speech → agent speech, from `/executions/{{id}}/debug`): "
         f"p50 {_fmt(percentile(srv, 50), '{:.0f}')} ms, p95 {_fmt(percentile(srv, 95), '{:.0f}')} ms over {len(srv)} turns",
         f"- Client-side turn latency (end of caller clip → agent audio in the browser): "
         f"p50 {_fmt(percentile(cli, 50), '{:.0f}')} ms, p95 {_fmt(percentile(cli, 95), '{:.0f}')} ms over {len(cli)} turns",
         f"- Total cost reported by the API: {cost:.2f} (`total_cost`, unit as returned)", "",
         "## Calls", "",
         "| scenario | status | termination | dur s | WER | CER | heard as | replies in caller lang | server p50 ms |",
         "|---|---|---|---|---|---|---|---|---|"]
    for s in scores:
        tl = [t["total_ms"] for t in s.server_latency if t["total_ms"] is not None]
        L.append(f"| {s.scenario} | {s.status} | {s.termination_reason or '–'} | {_fmt(s.duration_s, '{:.0f}')} | {_fmt(s.wer)} | "
                 f"{_fmt(s.cer)} | {s.user_lang_heard if s.wer is not None else '–'} | "
                 f"{'–' if s.reply_lang_ok is None else f'{s.reply_lang_ok:.0%}'} | {_fmt(percentile(tl, 50), '{:.0f}')} |")
    L += ["", "## Findings", ""]
    if not fs:
        L.append("No rule fired. Read the transcripts below before concluding the agent is fine.")
    for i, f in enumerate(sorted(fs, key=lambda f: ["high", "medium", "low"].index(f.severity)), 1):
        L += [f"### {i}. [{f.severity}] {f.title}", "",
              f"- **Likely component:** {f.component}. Why: {f.why_component}.",
              "- **Evidence:**", *[f"  - {e}" for e in f.evidence],
              f"- **Reproduce:** {f.reproduce}", ""]
    L += ["## Edge cases, for a human to judge", ""]
    for s in scores:
        if s.kind in ("silence", "interrupt", "out_of_scope"):
            exp = BY_ID[s.scenario].expect
            L += [f"**{s.scenario}** — expected: {exp}.", "",
                  f"- ended: client `{s.end_reason_client}`, API termination_reason `{s.termination_reason}`, hangup_by `{s.hangup_by}`"]
            if s.kind == "interrupt":
                L.append(f"- interrupted flag in transcript: {s.interrupted_flag}; "
                         f"agent speaking when barge-in started: {[c['agent_speaking_at_start'] for c in s.client_latency]}")
            L += [f"- agent: {_q(t, 220)} ({l})" for t, l in s.agent_replies] or ["- agent said nothing after the greeting"]
            L.append("")
    L += ["## Transcripts (what was said vs what Bolna heard)", ""]
    for s in scores:
        if s.wer is not None:
            L += [f"- **{s.scenario}**  said: {_q(s.script, 200)}  \n  heard: {_q(s.heard, 200)}"]
    L += ["", "Raw API responses: `raw/`. Browser logs: `calls/`. SQL: `results.sqlite` (see `queries.sql`)."]
    return "\n".join(L) + "\n"


def write_report(run_dir: Path) -> Path:
    scores = load(run_dir)
    fs = findings(scores)
    to_sqlite(scores, run_dir / "results.sqlite")
    out = run_dir / "REPORT.md"
    out.write_text(render(scores, fs, run_dir), encoding="utf-8")
    return out
