# bolna-voice-harness

A small test harness that phones a [Bolna](https://www.bolna.ai) voice agent with scripted callers in
**English, Hindi and Marathi**, pulls each call back from the Bolna API, and writes a short
root-cause style report: what went wrong, which part of the pipeline most likely caused it
(telephony / ASR / LLM / TTS), the evidence, and the command that reproduces it.

Built as a one-day exercise to learn how Bolna calls behave from the outside, the way a support
analyst would look at them: transcripts, execution records, per-turn latency, termination reasons.

## Improvement: start the call in the caller's language

**The problem (measured in the first run):** the agent starts every call in English and switches when the
caller speaks Hindi or Marathi. The switch cancels the reply that was already being prepared, and the
caller's first answer arrives about 0.6 s later. Sometimes the first reply comes out in English.

**The change:** one field documented on Bolna's [Web Call SDK page](https://www.bolna.ai/docs/developer-resources/sdks/web-call.md).
When the backend mints the session, it sends `agent_data: {"language": "hi"}` (or `"mr"`), so the call starts
in the caller's language. In the harness: `python -m harness.run calls ... --start-lang caller`. Same agent,
same caller audio, same scenarios.

**Result:** 6 Hindi/Marathi scenarios, 12 calls without the change (two runs) and 12 with it (two runs). Every
number comes from Bolna's own execution and debug records. Full table: [`COMPARE.md`](COMPARE.md).

| | before (starts in English) | after (starts in caller's language) |
|---|---|---|
| calls with a mid-call language switch | 12 of 12 | **0 of 12** |
| first turn: final transcript → LLM start, median | 595 ms | **2 ms** |
| first turn: caller stops → agent speaks, median | 2.03 s | **1.41 s** (−0.61 s, −30%) |
| all turns: caller stops → agent speaks, p50 | 1.90 s | **1.48 s** |
| replies in the caller's language | 20 of 22 | **21 of 21** |
| word error rate of the stored transcript, mean | 0.20 | **0.10** |
| calls where one sentence was cut in two | 5 of 12 | 6 of 12 (not fixed by this) |
| calls whose last answer is missing from the transcript | 2 of 12 | 1 of 12 |

It held run by run: both "after" runs (first-turn medians 1.53 s and 1.29 s) beat both "before" runs
(2.13 s and 1.97 s). The word-error drop comes mostly from the first fragment. Before the switch, the English
recogniser either romanised it ("Mazhe internet.") or it was dropped from the stored transcript.

**When this applies.** The page must know the caller's language before the call, for example from the app's
language setting or the page locale. With a wrong guess the agent still switches, as before. The greeting stays
in English because this agent has one `agent_welcome_message`. A per-language `welcome_message` in
`multilingual_config` would fix that. I did not test it.

## Results (first real run, 2026-12-11)

9 scripted web calls to one test agent, 17 measured agent turns, **$0.40** of trial credit
(40.25 cents by `total_cost`; the wallet dropped by the same amount). Full report: [`runs/run1/REPORT.md`](runs/run1/REPORT.md).
The raw API responses are in `tests/fixtures/run1/` and the tests run on them.

**What went wrong, most important first**

1. **The agent's answer to the caller's last question is missing from the stored transcript (2 of 9 calls).**
   In `hi_interrupt` the caller cut in with "रुकिए, बस सबसे सस्ता प्लान बताइए।" (stop, just tell me the cheapest
   plan); in `mr_out_of_scope` the caller asked who won yesterday's cricket match. In both, the debug logs show
   the right answer was generated and synthesized: "Basic प्लान है 40 Mbps… 399 रुपए" and a polite Marathi
   refusal that steers back to broadband. They were synthesized 8–9 s before the call ended, but the
   execution's transcript ends on the caller's question. Both came right after a cancelled reply (a barge-in,
   and a language-switch cancel). For an analyst reading call history or a webhook, these calls look
   unanswered. *Likely component: the conversation record, not ASR/LLM/TTS.* Not confirmed: whether the caller
   heard the audio. The recording endpoint returned 3.5–8.7 s clips for 19–33 s calls, so I did not use them.
2. **One spoken sentence is cut into two turns, and the agent starts answering the first half (4 of 8 calls).**
   "My internet has not been working since this morning" arrived as "My internet has not." | "Not been working…",
   and the agent began "I'm sorry for" before the caller finished. The cut repeats the boundary word
   ("has not." / "Not been", "internet." / "Net", "किमती." / "टीचे"). The caller audio has no pause over 150 ms at
   those points. It happened on clean audio too. *Likely component: ASR end-of-speech detection.*
3. **Switching from English to Hindi/Marathi adds about 0.6 s to the caller's first turn (6 of 6 calls).**
   The agent starts in English (`active_language: en`). On the first Hindi/Marathi sentence the debug log shows
   "Reply in progress cancelled for the switch to 'hi'". On exactly those turns, the time from final transcript to
   LLM start is 591–629 ms, against a median of 2 ms on every other turn. In `mr_noisy` the first fragment
   ("Mazhe internet.") did not trigger the switch, and the first reply started in English: "I can assist with".
   In `mr_out_of_scope` the first fragment was detected as Hindi and gated out for low confidence (0.468 < 0.7).
   *Likely component: the multilingual switch (an LLM-based language detector in the turn path).*

**Numbers**

| | English | Hindi | Marathi |
|---|---|---|---|
| word error rate, clean / 10 dB noise | 0.06 / 0.06 | 0.00 / 0.00 | 0.15 / 0.54 |
| turn latency p50 (caller stops → agent speaks) | 1.17 s (5 turns) | 1.86 s (6) | 2.01 s (6) |
| same, turns without a language switch | 1.17 s | 1.36 s | 1.44 s |
| replies in the caller's language | 100% | 100% | 100%, except 1 of 3 in `mr_noisy` |

All 17 turns: p50 1.44 s, p95 3.79 s (with 17 turns, p95 is the slowest turn). English WER is mostly the
repeated boundary word from finding 2. Marathi noisy WER is mostly the split ("किमती." | "टीचे") and the
romanised first fragment, not misheard words. Numbers are compared as digits ("five hundred" = "500").

**Edge cases.** Silence: the agent asked "Hey, are you still there" at 14 s (about 10 s after its greeting ended) and hung up at 24 s
(`inactivity_timeout`; account defaults `trigger_user_online_message_after: 10`, `hangup_after_silence: 20`).
Interruption: Bolna counted it (`user_interrupted_agent_count: 1`) and the agent stopped mid-list (finding 1 has
the rest). Out of scope: the agent declined correctly in Marathi (only in the logs, see finding 1).

**Limits, read before quoting any of this.** One run of 9 calls on one agent configuration, made by me. The
caller is synthetic speech (edge-tts), not people, and the noise is synthetic pink noise. It is a free-trial
account over web calls, not phone lines. The later before/after runs show how often findings repeat:
sentence splits in 5–6 of 12 calls per condition, and a missing last answer in 1–2 of 12. The language and
agent-config choices are mine (`agent/agent_config.json`). Before this run, two test calls (7.25 cents) found
and fixed bugs in the harness itself (see below). Total trial credit used for everything here: $1.36
(1 more check call and the 18 before/after calls cost $0.88).

## How it works

```
harness/make_audio.py   scripted caller turns -> WAV (edge-tts voices en-IN / hi-IN / mr-IN, synthetic speech)
                        + seeded pink-noise beds scaled to 10 dB SNR for the noisy variants
        │
harness/run.py calls    for each scenario: headless Chromium opens web/index.html
        │                 ├─ page uses Bolna's Web Call SDK (@bolna/web-call v3.1.0, from the CDN)
        │                 ├─ SDK fetches a session from harness/backend.py (127.0.0.1), which calls
        │                 │  POST https://api.bolna.ai/web-call/session with the API key server-side
        │                 └─ the SDK's microphone request is answered with a WebAudio stream that plays
        │                    the caller's turns on a fixed schedule (greeting wait, answer gaps, barge-in)
        │                 -> runs/<stamp>/calls/<scenario>.client.json  (events, run_id = execution id)
harness/run.py fetch    GET /executions/{id} and GET /executions/{id}/debug   -> runs/<stamp>/raw/
harness/run.py report   score (score.py) -> findings (report.py) -> REPORT.md + results.sqlite
```

What is scored per call:

| check | how |
|---|---|
| did Bolna hear what was said | word error rate and character error rate of all user messages vs the script (NFC, lowercase, punctuation and danda removed) |
| was it heard in the right language | language of the transcript (script + Hindi/Marathi function words and endings) |
| did the agent answer in the caller's language | same detector on each agent reply after the greeting |
| turn latency | from the debug bundle: `asr_end_to_user_end + llm_start_to_asr_end + tts_start_to_llm_start + agent_speech_to_tts_start` = caller end-of-speech to agent speech; p50/p95 (nearest rank) |
| turn splitting | more user messages than spoken turns = one sentence cut into several (end-of-speech detected too early) |
| silence | does the agent re-prompt, how does the call end (`termination_reason`, `hangup_by`) |
| interruption | Bolna's own `latency_data.interruption_stats` for a caller who talks over a long answer |
| out of scope | reply quoted for a human to judge, plus its language |

Component attribution is rule-based (for example: transcript wrong → ASR; transcript right but reply in
the wrong language → LLM/prompt; latency → the largest debug segment) and each finding says why. It is a
starting point for an analyst, not a verdict.

## Scenarios

| id | language | what |
|---|---|---|
| en_clean, hi_clean, mr_clean | en / hi / mr | outage complaint, then "plans under 500 rupees?" |
| en_noisy, hi_noisy, mr_noisy | en / hi / mr | same speech with pink noise at 10 dB SNR for the whole call |
| silence | – | caller says nothing for 30 s |
| hi_interrupt | hi | asks for all plans in detail, then cuts in 3 s later: "stop, just the cheapest" |
| mr_out_of_scope | mr | asks who won yesterday's cricket match |

The agent under test (`agent/agent_config.json`) is a support line for a fictional broadband company,
"Sampark Fiber". It uses Bolna's documented `multilingual_config` (en, hi, mr with automatic language
switching), Sarvam `saaras:v4` speech recognition, Sarvam `bulbul:v3` voice, and `gpt-4.1-mini`. Everything
else is Bolna's default.

## Run it

Needs Python 3.11, ffmpeg (only to regenerate audio), and a Bolna account (the free trial credit is plenty).

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # (bin/ on Linux/macOS)
.venv/Scripts/python -m playwright install chromium

bash scripts/save_key.sh            # hidden prompt; writes ~/.config/bolna-harness/api_key (mode 600)
python -m harness.run estimate      # worst-case billed minutes and dollars, before spending anything
python -m harness.run calls --agent-id <your agent id> --yes
python -m harness.run fetch  runs/<stamp>
python -m harness.run report runs/<stamp>    # offline; writes REPORT.md and results.sqlite
python -m harness.run calls --agent-id <id> --start-lang caller --yes   # same, each call starts in the caller's language
python -m harness.compare --before runs/<a> --after runs/<b> --scenarios hi_clean,mr_clean --out COMPARE.md
sqlite3 runs/<stamp>/results.sqlite < queries.sql
```

Create the agent with `POST https://api.bolna.ai/v2/agent` and the body in `agent/agent_config.json`,
or point `--agent-id` at any agent of yours. The key is read from the file (or `BOLNA_API_KEY`), sent only
from the local backend to api.bolna.ai, and never written to the repo or the logs. The session response's
SIP/TURN credentials go to the page and are never saved.

Tests (offline, recorded API responses in `tests/fixtures/`, run in CI on every push):

```bash
python -m pytest -q
```

## Things I learned building it

- **The SDK asks for the microphone twice.** It probes once (and stops that stream), then asks again for
  the call. A fake microphone that hands back the same stream both times sends silence: the first test
  call reached Bolna with 0 ms of caller speech, and the agent asked "Hey, are you still there" and hung up
  (`termination_reason: inactivity_timeout`). Fixed by handing out a clone per request.
- **Browser-side detection of the agent's voice was not reliable** in headless Chromium (the SDK's
  `volume-level` and an analyser on the remote audio both tracked the caller's clips rather than the agent).
  So turns are played on a fixed schedule, and every claim about what the agent did comes from Bolna's
  execution record, not from the browser.
- `total_cost` and the wallet balance are in **cents**; `conversation_duration` in seconds.
