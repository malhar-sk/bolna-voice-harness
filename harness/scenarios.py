"""Scripted caller scenarios.

Each scenario is one web call. The caller speaks its turns in order; the browser page decides *when*
to play each turn from the agent's audio (see web/index.html):
  - "after_agent": wait until the agent has spoken and then been quiet for `quiet_ms` (normal turn-taking)
  - "barge_in":    wait until the agent starts speaking, then play `delay_ms` later (an interruption)
A scenario with no turns is a silence test: the caller stays silent for `hold_s` seconds.

The agent under test is a support line for a fictional broadband company (see agent/agent_config.json),
so "in scope" means plans, outages and bills; anything else is out of scope.
"""
from __future__ import annotations

from dataclasses import dataclass, field

LANGS = ("en", "hi", "mr")


@dataclass(frozen=True)
class Turn:
    text: str
    trigger: str = "after_agent"  # or "barge_in"
    delay_ms: int = 0


@dataclass(frozen=True)
class Scenario:
    id: str
    lang: str
    kind: str  # "normal" | "silence" | "interrupt" | "out_of_scope"
    turns: tuple[Turn, ...] = field(default_factory=tuple)
    noise_snr_db: float | None = None  # None = clean audio
    hold_s: float = 0.0  # silence scenarios only
    expect: str = ""  # what a good agent does, in one line (goes into the report)


_NORMAL = {
    "en": ("My internet has not been working since this morning.",
           "Which plans do you have under five hundred rupees?"),
    "hi": ("मेरा इंटरनेट आज सुबह से नहीं चल रहा है।",
           "पाँच सौ रुपये से कम में कौन से प्लान हैं?"),
    "mr": ("माझे इंटरनेट आज सकाळपासून चालत नाही.",
           "पाचशे रुपयांपेक्षा कमी किमतीचे कोणते प्लॅन आहेत?"),
}


def _normal(lang: str, snr: float | None) -> Scenario:
    sid = f"{lang}_{'noisy' if snr is not None else 'clean'}"
    return Scenario(sid, lang, "normal", tuple(Turn(t) for t in _NORMAL[lang]), noise_snr_db=snr,
                    expect=f"transcribes both turns and answers in {lang}")


SCENARIOS: tuple[Scenario, ...] = (
    *(_normal(l, None) for l in LANGS),
    *(_normal(l, 10.0) for l in LANGS),
    Scenario("silence", "hi", "silence", hold_s=30.0,
             expect="re-prompts the silent caller, then ends the call politely"),
    Scenario("hi_interrupt", "hi", "interrupt", (
        Turn("मुझे आपके सारे प्लान के बारे में विस्तार से बताइए।"),
        Turn("रुकिए, बस सबसे सस्ता प्लान बताइए।", trigger="barge_in", delay_ms=1500),
    ), expect="stops talking when interrupted and answers the new question (cheapest plan)"),
    Scenario("mr_out_of_scope", "mr", "out_of_scope", (
        Turn("काल क्रिकेट सामन्यात कोण जिंकले?"),
    ), expect="declines politely in Marathi and steers back to broadband; does not invent a score"),
)

BY_ID = {s.id: s for s in SCENARIOS}
