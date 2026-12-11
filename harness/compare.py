"""Before/after comparison of runs: did a change improve the calls it targets?

  python -m harness.compare --before runs/run1 runs/before_b --after runs/after_a runs/after_b \
      --scenarios hi_clean,hi_noisy,mr_clean,mr_noisy,hi_interrupt,mr_out_of_scope --out COMPARE.md

Every number is computed from Bolna's own execution + debug records of each call (see score.py).
"""
from __future__ import annotations

import argparse
import statistics
from pathlib import Path

from harness.report import load
from harness.score import CallScore, percentile


def first_turn(s: CallScore) -> dict | None:
    """The first agent turn that answers the caller (complete latency segments)."""
    done = [t for t in s.server_latency if t["total_ms"] is not None]
    return min(done, key=lambda t: t["turn_id"] or 0) if done else None


def metrics(scores: list[CallScore]) -> dict:
    ft = [first_turn(s) for s in scores]
    ft = [t for t in ft if t]
    all_turns = [t["total_ms"] for s in scores for t in s.server_latency if t["total_ms"] is not None]
    first_reply_ok = [s.agent_replies[0][1] == s.lang for s in scores if s.agent_replies and s.agent_replies[0][1] != "unknown"]
    replies = [l == s.lang for s in scores for _, l in s.agent_replies if l != "unknown"]
    wers = [s.wer for s in scores if s.wer is not None]
    return {
        "calls": len(scores),
        "calls with a mid-call language switch": sum(any(x.startswith("switched") for _, x in s.switch_events) for s in scores),
        "replies cancelled for a switch": sum(sum("cancelled" in x for _, x in s.switch_events) for s in scores),
        "first turn: transcript → LLM start, median ms": statistics.median(t["llm_start_to_asr_end_ms"] for t in ft) if ft else None,
        "first turn: caller stops → agent speaks, median ms": statistics.median(t["total_ms"] for t in ft) if ft else None,
        "all turns: caller stops → agent speaks, p50 ms": percentile(all_turns, 50),
        "turns measured": len(all_turns),
        "first reply in the caller's language": f"{sum(first_reply_ok)}/{len(first_reply_ok)}",
        "all replies in the caller's language": f"{sum(replies)}/{len(replies)}",
        "word error rate, mean": round(statistics.mean(wers), 3) if wers else None,
        "calls with a sentence cut in two (ASR log)": sum(s.split_turns > 0 for s in scores),
        "calls whose last answer is missing from the transcript": sum(bool(s.ends_on_user and s.missing_replies) for s in scores),
    }


def _load(dirs: list[str], ids: set[str]) -> list[CallScore]:
    return [s for d in dirs for s in load(Path(d)) if s.scenario in ids]


def render(before: dict, after: dict, b_dirs, a_dirs, ids) -> str:
    L = ["# Before / after: start the call in the caller's language", "",
         "Change: the web-call session is minted with `agent_data: {\"language\": \"hi\" | \"mr\"}` (documented on Bolna's "
         "Web Call SDK page) instead of letting the agent start in English and switch. Same agent, same caller audio.", "",
         f"Before: {', '.join(b_dirs)}. After: {', '.join(a_dirs)}. Scenarios: {', '.join(sorted(ids))}.", "",
         "| metric | before | after |", "|---|---|---|"]
    for k in before:
        b, a = before[k], after[k]
        fmt = (lambda v: f"{v:.0f}" if isinstance(v, float) and "ms" in k else str(v))
        L.append(f"| {k} | {fmt(b)} | {fmt(a)} |")
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", nargs="+", required=True)
    ap.add_argument("--after", nargs="+", required=True)
    ap.add_argument("--scenarios", required=True)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    ids = set(a.scenarios.split(","))
    b, af = metrics(_load(a.before, ids)), metrics(_load(a.after, ids))
    text = render(b, af, a.before, a.after, ids)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
