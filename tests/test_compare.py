"""Before/after on the recorded runs: start the web call in the caller's language (agent_data.language)."""
from pathlib import Path

from harness.compare import _load, metrics

FIX = Path(__file__).parent / "fixtures"
IDS = {"hi_clean", "hi_noisy", "mr_clean", "mr_noisy", "hi_interrupt", "mr_out_of_scope"}


def test_start_language_removes_the_switch():
    before = metrics(_load([str(FIX / "run1"), str(FIX / "before_b")], IDS))
    after = metrics(_load([str(FIX / "after_a"), str(FIX / "after_b")], IDS))
    assert before["calls"] == after["calls"] == 12
    assert before["calls with a mid-call language switch"] == 12 and after["calls with a mid-call language switch"] == 0
    assert before["first turn: transcript → LLM start, median ms"] > 500 > 10 > after["first turn: transcript → LLM start, median ms"]
    assert after["first turn: caller stops → agent speaks, median ms"] < before["first turn: caller stops → agent speaks, median ms"]
    # not fixed by this change: sentences still get cut in two about as often
    assert abs(after["calls with a sentence cut in two (ASR log)"] - before["calls with a sentence cut in two (ASR log)"]) <= 2
