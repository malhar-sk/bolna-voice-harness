"""Report pipeline on a real recorded run (tests/fixtures/run1: browser logs + Bolna API responses, unedited
except that the execution's recording URL and SIP call id were removed)."""
import shutil
import sqlite3
from pathlib import Path

import pytest

from harness.report import findings, load, write_report

FIX = Path(__file__).parent / "fixtures" / "run1"


@pytest.fixture()
def run_dir(tmp_path):
    d = tmp_path / "run1"
    shutil.copytree(FIX, d)
    return d


def test_every_call_loads_and_scores(run_dir):
    scores = load(run_dir)
    assert len(scores) == 9
    for s in scores:
        assert s.run_id and s.status
        if s.kind == "normal":
            assert s.wer is not None and s.cer is not None


def test_report_and_sqlite(run_dir):
    out = write_report(run_dir)
    text = out.read_text(encoding="utf-8")
    for section in ("## Summary", "## Calls", "## Findings", "## Edge cases", "## Transcripts"):
        assert section in text
    db = sqlite3.connect(run_dir / "results.sqlite")
    assert db.execute("select count(*) from calls").fetchone()[0] == 9
    assert db.execute("select count(*) from turns where total_ms is not null").fetchone()[0] > 0
    for q in (Path(__file__).parent.parent / "queries.sql").read_text().split(";"):
        if "SELECT" in q:
            db.execute(q).fetchall()  # every example query runs on the real data


def test_findings_name_a_component_and_reproduction(run_dir):
    for f in findings(load(run_dir)):
        assert f.component and f.why_component and f.evidence
        assert "--scenarios" in f.reproduce


def test_recorded_run_findings(run_dir):
    """The findings this recorded run actually produced (see README 'Results')."""
    fs = {f.title.split(":")[0] if ":" in f.title else f.title: f for f in findings(load(run_dir))}
    missing = next(f for f in findings(load(run_dir)) if "missing from the stored transcript" in f.title)
    assert missing.scenarios == ["hi_interrupt", "mr_out_of_scope"]
    split = next(f for f in findings(load(run_dir)) if "cut into separate turns" in f.title)
    assert split.scenarios == ["en_clean", "en_noisy", "mr_noisy", "mr_out_of_scope"]
    switch = next(f for f in findings(load(run_dir)) if "switching from English" in f.title)
    assert len(switch.scenarios) == 6 and any("591–629 ms" in e for e in switch.evidence)
    assert fs  # every finding has a title
