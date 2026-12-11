"""Scoring: pure functions over one call's recorded data (client log + Bolna execution + debug bundle).

Nothing here touches the network, so tests/ runs it on recorded fixtures.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field

# ---------------------------------------------------------------- text

_PUNCT = re.compile(r"[^\w\s]|_", re.UNICODE)


def normalize(text: str) -> str:
    """NFC, lowercase, drop punctuation (incl. danda), collapse spaces. Devanagari marks are \\w, so they stay."""
    t = unicodedata.normalize("NFC", text or "").lower().replace("।", " ").replace("॥", " ")
    t = "".join(ch if (ch.isalnum() or ch.isspace() or unicodedata.category(ch).startswith("M")) else " " for ch in t)
    return " ".join(t.split())


def _edits(ref: list, hyp: list) -> int:
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1]


def wer(ref: str, hyp: str) -> float:
    r, h = normalize(ref).split(), normalize(hyp).split()
    if not r:
        return 0.0 if not h else 1.0
    return _edits(r, h) / len(r)


def cer(ref: str, hyp: str) -> float:
    r, h = list(normalize(ref).replace(" ", "")), list(normalize(hyp).replace(" ", ""))
    if not r:
        return 0.0 if not h else 1.0
    return _edits(r, h) / len(r)


# ---------------------------------------------------------------- language

_DEV = re.compile(r"[ऀ-ॿ]")
_LAT = re.compile(r"[A-Za-z]")
_TOK = re.compile(r"[ऀ-ॿ]+|[A-Za-z]+")
# Function words and endings that separate Marathi from Hindi (both Devanagari).
_MR = {"आहे", "आहेत", "नाही", "नाहीत", "आणि", "मध्ये", "तुम्ही", "तुमच्या", "तुमचे", "तुमची", "तुमचा", "आम्ही",
       "आमच्या", "आमचे", "कृपया", "काय", "कोणते", "कोणता", "कोणती", "किती", "सांगा", "करा", "शकता", "शकतो",
       "मी", "माझे", "माझा", "माझी", "हे", "ही", "हा", "ते", "त्या", "होईल", "आज", "पण", "म्हणून", "करू", "येईल",
       "सकाळपासून", "पेक्षा", "कमी", "बद्दल", "मदत", "नमस्कार"}
_HI = {"है", "हैं", "नहीं", "और", "में", "आप", "आपके", "आपका", "आपकी", "हम", "हमारे", "मैं", "मेरा", "मेरी",
       "क्या", "कौन", "कितने", "कितना", "बताइए", "बताएं", "करें", "सकते", "सकता", "यह", "वह", "से", "को", "का",
       "की", "के", "लिए", "भी", "हो", "था", "रहा", "रही", "कृपया", "मदद", "नमस्ते", "कम", "बारे"}
_SHARED = {"कृपया", "मदद", "कम", "आज"}
_MR_SUFFIX = re.compile(r"(ाचे|ाची|ाचा|ाच्या|ांना|ांचे|ांची|ाला|ामध्ये|पासून|पेक्षा|ीत|ात)$")


def detect_lang(text: str) -> str:
    """'en', 'hi', 'mr', or 'unknown'. Romanised Hindi/Marathi reads as 'en' (a known limit)."""
    if not text or not text.strip():
        return "unknown"
    dev, lat = len(_DEV.findall(text)), len(_LAT.findall(text))
    if dev == 0:
        return "en" if lat else "unknown"
    if lat > dev:
        return "en"
    toks = _TOK.findall(text)
    mr = sum(t in _MR and t not in _SHARED for t in toks) + sum(bool(_MR_SUFFIX.search(t)) for t in toks if t not in _HI)
    hi = sum(t in _HI and t not in _SHARED for t in toks)
    return "mr" if mr > hi else "hi"


# ---------------------------------------------------------------- transcript

@dataclass
class Msg:
    role: str  # "user" | "agent"
    text: str
    interrupted: bool = False


def messages(execution: dict, debug: dict) -> list[Msg]:
    """Structured transcript from the debug bundle; falls back to the execution's plain transcript."""
    rows = ((debug or {}).get("progression") or {}).get("transcript") or []
    out = [Msg("agent" if r.get("role") in ("agent", "assistant") else "user", r.get("text") or "", bool(r.get("interrupted")))
           for r in rows if r.get("kind", "message") == "message" and r.get("role")]
    if out:
        return out
    for line in (execution.get("transcript") or "").splitlines():
        m = re.match(r"\s*(assistant|agent|user)\s*:\s*(.*)", line, re.I)
        if m:
            out.append(Msg("user" if m.group(1).lower() == "user" else "agent", m.group(2)))
    return out


# ---------------------------------------------------------------- latency

SEGMENTS = ("asr_end_to_user_end_ms", "llm_start_to_asr_end_ms", "tts_start_to_llm_start_ms", "agent_speech_to_tts_start_ms")
SEGMENT_COMPONENT = {"asr_end_to_user_end_ms": "ASR (endpointing)", "llm_start_to_asr_end_ms": "pipeline hand-off",
                     "tts_start_to_llm_start_ms": "LLM (time to first token)", "agent_speech_to_tts_start_ms": "TTS (first audio)"}


def server_turn_latencies(debug: dict) -> list[dict]:
    """Per agent turn: the four consecutive segments from caller end-of-speech to agent speech, and their sum.
    Turns missing any segment are kept with total=None (e.g. the welcome message)."""
    out = []
    for t in ((debug or {}).get("progression") or {}).get("turns") or []:
        segs = {k: t.get(k) for k in SEGMENTS}
        total = sum(segs.values()) if all(isinstance(v, (int, float)) for v in segs.values()) else None
        out.append({"turn_id": t.get("turn_id"), **segs, "llm_duration_ms": t.get("llm_duration_ms"), "total_ms": total})
    return out


def client_turn_latencies(client: dict) -> list[dict]:
    """End of our caller clip -> next agent audio onset seen by the browser (includes network both ways)."""
    onsets = sorted(client.get("onsets") or [])
    out = []
    for t in client.get("turns") or []:
        nxt = next((o for o in onsets if o > t["end_ms"]), None)
        out.append({"index": t["index"], "latency_ms": None if nxt is None else nxt - t["end_ms"],
                    "agent_speaking_at_start": t.get("agent_speaking_at_start")})
    return out


def percentile(xs: list[float], p: float) -> float | None:
    """Nearest-rank percentile. With few samples p95 is simply the largest value; reports say so."""
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return xs[max(0, math.ceil(p / 100 * len(xs)) - 1)]


# ---------------------------------------------------------------- one call

WER_FLAG = 0.25


@dataclass
class CallScore:
    scenario: str
    kind: str
    lang: str
    noisy: bool
    run_id: str | None
    status: str | None = None
    termination_reason: str | None = None
    hangup_by: str | None = None
    duration_s: float | None = None
    cost: float | None = None
    end_reason_client: str | None = None
    script: str = ""
    heard: str = ""
    wer: float | None = None
    cer: float | None = None
    user_lang_heard: str = "unknown"
    agent_replies: list = field(default_factory=list)  # [(text, lang)]
    reply_lang_ok: float | None = None  # fraction of agent replies (after the greeting) in the caller's language
    server_latency: list = field(default_factory=list)
    client_latency: list = field(default_factory=list)
    interrupted_flag: bool | None = None
    agent_spoke_after_greeting: bool | None = None
    errors: list = field(default_factory=list)


def score_call(scenario, client: dict, execution: dict, debug: dict) -> CallScore:
    tel = execution.get("telephony_data") or {}
    end = next((e for e in reversed(client.get("events", [])) if e["type"] == "call-end"), None)
    s = CallScore(scenario.id, scenario.kind, scenario.lang, scenario.noise_snr_db is not None, client.get("run_id"),
                  execution.get("status"), execution.get("termination_reason"), tel.get("hangup_by"),
                  execution.get("conversation_duration"), execution.get("total_cost"),
                  end.get("reason") if end else None)
    s.errors = [e for e in client.get("events", []) if e["type"] in ("error", "start-rejected", "harness-error")]
    if execution.get("error_message"):
        s.errors.append({"type": "execution-error", "message": execution["error_message"]})
    msgs = messages(execution, debug)
    users = [m for m in msgs if m.role == "user" and m.text.strip()]
    agents = [m for m in msgs if m.role == "agent" and m.text.strip()]
    s.script = " ".join(t.text for t in scenario.turns)
    s.heard = " ".join(m.text for m in users)
    if scenario.turns:
        s.wer, s.cer = round(wer(s.script, s.heard), 3), round(cer(s.script, s.heard), 3)
        s.user_lang_heard = detect_lang(s.heard)
    # Replies after the first user message (the greeting is fixed text, not a reply).
    first_user = next((i for i, m in enumerate(msgs) if m.role == "user" and m.text.strip()), None)
    replies = [m for m in msgs[first_user:] if m.role == "agent" and m.text.strip()] if first_user is not None else []
    s.agent_replies = [(m.text, detect_lang(m.text)) for m in replies]
    if replies:
        s.reply_lang_ok = round(sum(l == scenario.lang for _, l in s.agent_replies) / len(replies), 2)
    s.server_latency = server_turn_latencies(debug)
    s.client_latency = client_turn_latencies(client)
    if scenario.kind == "interrupt":
        s.interrupted_flag = any(m.interrupted for m in msgs)
    if scenario.kind == "silence":
        s.agent_spoke_after_greeting = len(agents) > 1
    return s
