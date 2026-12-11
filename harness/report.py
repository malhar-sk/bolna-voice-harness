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


def _unanswered(s: CallScore) -> list:
    """Replies synthesized after the caller's last stored message, when the stored transcript ends on the caller."""
    return [(t, x) for t, x in s.missing_replies if s.user_texts] if s.ends_on_user else []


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
    # 2. The agent answered, but the stored transcript ends on the caller's unanswered question
    gone = [s for s in scores if _unanswered(s)]
    if gone:
        ev = []
        for s in gone:
            t, text = _unanswered(s)[-1]
            ev.append(f"{s.scenario}: stored transcript ends with the caller: {_q(s.user_texts[-1], 60)}; the debug logs show the "
                      f"reply {_q(text, 90)} synthesized at {t:.1f} s, call disconnected at {s.disconnect_s:.1f} s")
            if s.kind == "interrupt":
                ev.append(f"{s.scenario}: the reply before it was cut off by the caller's barge-in "
                          f"(interruption_stats user_interrupted_agent_count={s.interruptions.get('user_interrupted_agent_count')})")
            else:
                cancels = [(ct, x) for ct, x in s.switch_events if "cancelled" in x]
                if cancels:
                    ev.append(f"{s.scenario}: just before it, at {cancels[-1][0]:.1f} s: {_q(cancels[-1][1], 70)}")
        out.append(Finding("high", f"{len(gone)} of {len(scores)} calls: the agent's answer to the caller's last question is missing "
                           "from the stored transcript", "platform (conversation record after a cancelled reply)",
                           "the LLM answered correctly and TTS produced the audio text well before hang-up, so ASR/LLM/TTS did "
                           "their part; the gap is in what was written to the execution transcript (whether the audio was "
                           "heard could not be confirmed: the recording API returned a clip much shorter than the call)",
                           ev, _repro([s.scenario for s in gone]), [s.scenario for s in gone]))
    # 3. One spoken sentence cut into several turns (end-of-speech detected too early)
    split = [x for x in scores if x.split_turns > 0]
    if split:
        out.append(Finding("medium", f"{len(split)} of {sum(1 for x in scores if x.turns_expected)} calls: one caller sentence was "
                           "cut into separate turns, and the agent started answering the first half",
                           "ASR (endpointing / end-of-speech detection)",
                           "each caller turn is one continuous clip with no pause over 150 ms, yet the ASR log has more final "
                           "segments than turns spoken; the cut falls inside a phrase and the boundary word is often repeated",
                           [f"{x.scenario}: {len(x.asr_segments)} final ASR segments for {x.turns_expected} spoken turns: "
                            + " | ".join(_q(t, 45) for _, t in x.asr_segments) for x in split]
                           + [f"{x.scenario}: agent replies to the first half: " + ", ".join(_q(t, 40) for t, _ in x.agent_replies[:1])
                              for x in split if x.agent_replies][:2],
                           _repro([x.scenario for x in split]), [x.scenario for x in split]))
    # 4. Transcription (only where the record is complete and unsplit: otherwise the gap is explained above)
    for s in scores:
        if s.wer is None or s.kind == "silence" or s.split_turns or _unanswered(s):
            continue
        if s.user_lang_heard not in (s.lang, "unknown") and s.lang != "en":
            out.append(Finding("high", f"{s.scenario}: {LANG_NAME[s.lang]} speech was transcribed as {LANG_NAME[s.user_lang_heard]}",
                               "ASR (language setting)", "the transcript itself is in the wrong language",
                               [f"said: {_q(s.script)}", f"heard: {_q(s.heard)}", f"WER {s.wer:.2f}, CER {s.cer:.2f}"],
                               _repro([s.scenario]), [s.scenario]))
        elif s.wer > WER_FLAG:
            clean = by.get(s.scenario.replace("_noisy", "_clean")) if s.noisy else None
            why = (f"same speech scored WER {clean.wer:.2f} without noise, so noise robustness is the difference"
                   if clean and clean.wer is not None else "transcript differs from the script beyond number formatting")
            out.append(Finding("medium", f"{s.scenario}: transcript misses what was said (WER {s.wer:.2f})", "ASR", why,
                               [f"said: {_q(s.script)}", f"heard: {_q(s.heard)}", f"WER {s.wer:.2f}, CER {s.cer:.2f}"],
                               _repro([s.scenario]), [s.scenario]))
    # 5. Language: switching away from the starting language
    sw = [s for s in scores if any(x.startswith("switched") for _, x in s.switch_events)]
    if sw:
        sw_ms = [t["llm_start_to_asr_end_ms"] for s in sw for t in s.server_latency if (t["llm_start_to_asr_end_ms"] or 0) > 100]
        other = [t["llm_start_to_asr_end_ms"] for s in scores for t in s.server_latency
                 if t["llm_start_to_asr_end_ms"] is not None and t["llm_start_to_asr_end_ms"] <= 100]
        early_en = [(s, t) for s in sw if s.lang != "en" for t, l in s.agent_replies[:1] if l == "en"]
        gated = [(s, x) for s in sw for _, x in s.switch_events if "not switched" in x]
        ev = [f"{len(sw)} calls switched language mid-call (agent starts in English): "
              + ", ".join(f"{s.scenario} ({next(x for _, x in s.switch_events if x.startswith('switched'))[:16]})" for s in sw),
              f"turns where a switch happened: {len(sw_ms)}, time from final transcript to LLM start "
              f"{min(sw_ms):.0f}–{max(sw_ms):.0f} ms; all other turns: median {percentile(other, 50):.0f} ms" if sw_ms and other else ""]
        ev += [f"{s.scenario}: first reply was in English: {_q(t, 50)} (to the fragment {_q(s.user_texts[0], 40)})" for s, (t, _) in
               [(s, s.agent_replies[0]) for s, _ in early_en]]
        ev += [f"{s.scenario}: {_q(x, 90)}" for s, x in gated]
        out.append(Finding("medium", "switching from English to Hindi/Marathi adds about 0.6 s to the caller's first turn",
                           "platform (multilingual language switch)",
                           "the debug log shows 'Reply in progress cancelled for the switch' on exactly the turns with the extra "
                           "~600 ms between final transcript and LLM start; turns without a switch spend a few ms there",
                           [e for e in ev if e], _repro([s.scenario for s in sw]), [s.scenario for s in sw]))
    # 6. Reply language (when not already explained by a split first fragment)
    for s in scores:
        if s.reply_lang_ok is not None and s.reply_lang_ok < 1.0 and s.kind != "silence" and not s.split_turns:
            wrong = [(t, l) for t, l in s.agent_replies if l != s.lang]
            out.append(Finding("medium", f"{s.scenario}: agent replied in {LANG_NAME[wrong[0][1]]} to a {LANG_NAME[s.lang]} caller",
                               "LLM (prompt / language config)", "the caller's words reached the LLM in the right language",
                               [f"agent ({l}): {_q(t)}" for t, l in wrong[:2]], _repro([s.scenario]), [s.scenario]))
    # 7. Latency: slow turns that are not explained by a language switch
    turns = [(s.scenario, t) for s in scores for t in s.server_latency if t["total_ms"] is not None]
    slow = [(sid, t) for sid, t in turns if t["total_ms"] > LATENCY_FLAG_MS and t["llm_start_to_asr_end_ms"] <= 100]
    if slow:
        seg_tot = {k: sum(t[k] for _, t in slow) for k in SEGMENTS}
        top = max(seg_tot, key=seg_tot.get)
        out.append(Finding("low", f"{len(slow)} of {len(turns)} turns took over {LATENCY_FLAG_MS} ms without a language switch",
                           SEGMENT_COMPONENT[top],
                           f"in those turns `{top}` is the largest share of the delay ({seg_tot[top] / sum(seg_tot.values()):.0%})",
                           [f"{sid} turn {t['turn_id']}: total {t['total_ms']:.0f} ms = " +
                            " + ".join(f"{k.replace('_ms', '')} {t[k]:.0f}" for k in SEGMENTS) for sid, t in slow[:4]],
                           _repro(sorted({sid for sid, _ in slow})), sorted({sid for sid, _ in slow})))
    # 8. Edge cases
    s = next((x for x in scores if x.kind == "silence"), None)
    if s and s.status and not s.online_checks:
        out.append(Finding("low", "silent caller: the agent never re-prompted", "agent config (silence handling)",
                           "no agent message after the greeting while the caller was silent",
                           [f"termination_reason={s.termination_reason}; duration {s.duration_s}s"], _repro([s.scenario]), [s.scenario]))
    s = next((x for x in scores if x.kind == "interrupt"), None)
    if s and s.status and not s.interruptions.get("user_interrupted_agent_count"):
        out.append(Finding("medium", "caller talked over the agent, but Bolna recorded no interruption", "ASR / VAD (barge-in detection)",
                           "the barge-in clip was timed to land during the agent's answer; interruption_stats counted none",
                           [f"interruption_stats: {json.dumps(s.interruptions)}"], _repro([s.scenario]), [s.scenario]))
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
    cost = sum(s.cost or 0 for s in scores)
    L = [f"# Run report: {run_dir.name}", "",
         f"{len(scores)} scripted web calls to one Bolna agent. Caller audio is synthetic speech (edge-tts); "
         "noisy calls add pink noise at 10 dB SNR. Small sample: read numbers as indications, not benchmarks.", "",
         "## Summary", "",
         f"- Findings: {len(fs)} ({sum(f.severity == 'high' for f in fs)} high, {sum(f.severity == 'medium' for f in fs)} medium, "
         f"{sum(f.severity == 'low' for f in fs)} low)",
         f"- Server-side turn latency (caller end-of-speech → agent speech, from `/executions/{{id}}/debug`): "
         f"p50 {_fmt(percentile(srv, 50), '{:.0f}')} ms, p95 {_fmt(percentile(srv, 95), '{:.0f}')} ms over {len(srv)} turns"
         f"{' (with this few turns, p95 is the slowest turn)' if 0 < len(srv) < 20 else ''}",
         f"- Cost: {cost:.2f} cents (sum of `total_cost`; ${cost / 100:.2f})", "",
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
                L.append(f"- Bolna interruption_stats: {json.dumps(s.interruptions)}")
            if s.online_checks:
                L.append(f"- agent asked \u201care you still there?\u201d {s.online_checks} time(s)")
            if s.kind != "silence":
                L += [f"- agent: {_q(t, 220)} ({l})" for t, l in s.agent_replies] or ["- no agent reply in the stored transcript"]
            L += [f"- synthesized at {t:.1f} s but not in the stored transcript: {_q(x, 220)}" for t, x in s.missing_replies]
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
