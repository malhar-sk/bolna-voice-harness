# Run report: run1

9 scripted web calls to one Bolna agent. Caller audio is synthetic speech (edge-tts); noisy calls add pink noise at 10 dB SNR. Small sample: read numbers as indications, not benchmarks.

## Summary

- Findings: 4 (1 high, 2 medium, 1 low)
- Server-side turn latency (caller end-of-speech → agent speech, from `/executions/{id}/debug`): p50 1444 ms, p95 3790 ms over 17 turns (with this few turns, p95 is the slowest turn)
- Cost: 40.25 cents (sum of `total_cost`; $0.40)

## Calls

| scenario | status | termination | dur s | WER | CER | heard as | replies in caller lang | server p50 ms |
|---|---|---|---|---|---|---|---|---|
| en_clean | completed | user_hung_up | 33 | 0.06 | 0.04 | en | 100% | 1126 |
| en_noisy | completed | user_hung_up | 33 | 0.06 | 0.04 | en | 100% | 1218 |
| hi_clean | completed | user_hung_up | 34 | 0.00 | 0.00 | hi | 100% | 1358 |
| hi_interrupt | completed | user_hung_up | 27 | 0.00 | 0.00 | hi | 100% | 1864 |
| hi_noisy | completed | user_hung_up | 34 | 0.00 | 0.00 | hi | 100% | 1260 |
| mr_clean | completed | user_hung_up | 33 | 0.15 | 0.10 | mr | 100% | 2900 |
| mr_noisy | completed | user_hung_up | 33 | 0.54 | 0.32 | mr | 67% | 1444 |
| mr_out_of_scope | completed | user_hung_up | 19 | 0.60 | 0.52 | mr | – | 2013 |
| silence | completed | inactivity_timeout | 24 | – | – | – | – | – |

## Findings

### 1. [high] 2 of 9 calls: the agent's answer to the caller's last question is missing from the stored transcript

- **Likely component:** platform (conversation record after a cancelled reply). Why: the LLM answered correctly and TTS produced the audio text well before hang-up, so ASR/LLM/TTS did their part; the gap is in what was written to the execution transcript (whether the audio was heard could not be confirmed: the recording API returned a clip much shorter than the call).
- **Evidence:**
  - hi_interrupt: stored transcript ends with the caller: “रुकिए, बस सबसे सस्ता प्लान बताइए।”; the debug logs show the reply “Basic प्लान है 40 Mbps स्पीड के साथ, जिसकी कीमत 399 रुपए प्रति माह है।” synthesized at 18.2 s, call disconnected at 27.1 s
  - hi_interrupt: the reply before it was cut off by the caller's barge-in (interruption_stats user_interrupted_agent_count=1)
  - mr_out_of_scope: stored transcript ends with the caller: “त्यात कोण जिंकले?”; the debug logs show the reply “माफ करा, मी फक्त Sampark Fiber इंटरनेट, प्लॅन्स आणि बिलांसाठी मदत करू शकतो. कृपया तुमचा प्…” synthesized at 11.0 s, call disconnected at 19.0 s
  - mr_out_of_scope: just before it, at 9.9 s: “Reply in progress cancelled for the switch to 'mr'”
- **Reproduce:** `python -m harness.run calls --agent-id <id> --scenarios hi_interrupt,mr_out_of_scope --yes`, then `fetch` and `report`

### 2. [medium] 4 of 8 calls: one caller sentence was cut into separate turns, and the agent started answering the first half

- **Likely component:** ASR (endpointing / end-of-speech detection). Why: each caller turn is one continuous clip with no pause over 150 ms, yet the ASR log has more final segments than turns spoken; the cut falls inside a phrase and the boundary word is often repeated.
- **Evidence:**
  - en_clean: 3 final ASR segments for 2 spoken turns: “My internet has not.” | “Not been working since this morning.” | “Which plans do you have under 500 rupees?”
  - en_noisy: 3 final ASR segments for 2 spoken turns: “My internet.” | “Net has not been working since this morning.” | “Which plans do you have under five hundred ru…”
  - mr_noisy: 4 final ASR segments for 2 spoken turns: “Mazhe internet.” | “Net aaj sakalpasun chalat nahi.” | “₹500 पेक्षा कमी किमती.” | “टीचे कोणते प्लॅन आहे?”
  - mr_out_of_scope: 2 final ASR segments for 1 spoken turns: “Kaal cricket samnyat.” | “Tyat kon jinkale?”
  - en_clean: agent replies to the first half: “I’m sorry for”
  - en_noisy: agent replies to the first half: “Sorry to hear that.”
- **Reproduce:** `python -m harness.run calls --agent-id <id> --scenarios en_clean,en_noisy,mr_noisy,mr_out_of_scope --yes`, then `fetch` and `report`

### 3. [medium] switching from English to Hindi/Marathi adds about 0.6 s to the caller's first turn

- **Likely component:** platform (multilingual language switch). Why: the debug log shows 'Reply in progress cancelled for the switch' on exactly the turns with the extra ~600 ms between final transcript and LLM start; turns without a switch spend a few ms there.
- **Evidence:**
  - 6 calls switched language mid-call (agent starts in English): hi_clean (switched en → hi), hi_interrupt (switched en → hi), hi_noisy (switched en → hi), mr_clean (switched en → mr), mr_noisy (switched en → mr), mr_out_of_scope (switched en → mr)
  - turns where a switch happened: 6, time from final transcript to LLM start 591–629 ms; all other turns: median 2 ms
  - mr_noisy: first reply was in English: “I can assist with” (to the fragment “Mazhe internet.”)
  - mr_out_of_scope: “not switched to hi: gated:low_confidence (confidence 0.468 < 0.7)”
- **Reproduce:** `python -m harness.run calls --agent-id <id> --scenarios hi_clean,hi_interrupt,hi_noisy,mr_clean,mr_noisy,mr_out_of_scope --yes`, then `fetch` and `report`

### 4. [low] 2 of 17 turns took over 1500 ms without a language switch

- **Likely component:** ASR (endpointing). Why: in those turns `asr_end_to_user_end_ms` is the largest share of the delay (61%).
- **Evidence:**
  - hi_interrupt turn 2: total 1864 ms = asr_end_to_user_end 950 + llm_start_to_asr_end 5 + tts_start_to_llm_start 640 + agent_speech_to_tts_start 268
  - mr_clean turn 2: total 2900 ms = asr_end_to_user_end 1975 + llm_start_to_asr_end 2 + tts_start_to_llm_start 755 + agent_speech_to_tts_start 168
- **Reproduce:** `python -m harness.run calls --agent-id <id> --scenarios hi_interrupt,mr_clean --yes`, then `fetch` and `report`

## Edge cases, for a human to judge

**hi_interrupt** — expected: stops talking when interrupted and answers the new question (cheapest plan).

- ended: client `local-hangup`, API termination_reason `user_hung_up`, hangup_by `Recipient`
- Bolna interruption_stats: {"user_speaking_ms": 4, "agent_speaking_ms": 16095, "total_interruptions": 1, "talk_to_listen_ratio": 100.0, "barge_in_recovery_rate": 100.0, "barge_in_recovery_count": 1, "longest_agent_monologue_ms": 8084, "agent_interrupted_user_count": 0, "user_interrupted_agent_count": 1}
- agent: “हमारे प्लान हैं: Basic 40 Mbps” (hi)
- synthesized at 18.2 s but not in the stored transcript: “Basic प्लान है 40 Mbps स्पीड के साथ, जिसकी कीमत 399 रुपए प्रति माह है।”

**mr_out_of_scope** — expected: declines politely in Marathi and steers back to broadband; does not invent a score.

- ended: client `local-hangup`, API termination_reason `user_hung_up`, hangup_by `Recipient`
- no agent reply in the stored transcript
- synthesized at 11.0 s but not in the stored transcript: “माफ करा, मी फक्त Sampark Fiber इंटरनेट, प्लॅन्स आणि बिलांसाठी मदत करू शकतो. कृपया तुमचा प्रश्न त्या विषयांवर विचारा.”

**silence** — expected: re-prompts the silent caller, then ends the call politely.

- ended: client `remote-hangup`, API termination_reason `inactivity_timeout`, hangup_by `Agent`
- agent asked “are you still there?” 1 time(s)

## Transcripts (what was said vs what Bolna heard)

- **en_clean**  said: “My internet has not been working since this morning. Which plans do you have under five hundred rupees?”  
  heard: “My internet has not. Not been working since this morning. Which plans do you have under 500 rupees?”
- **en_noisy**  said: “My internet has not been working since this morning. Which plans do you have under five hundred rupees?”  
  heard: “My internet. Net has not been working since this morning. Which plans do you have under five hundred rupees?”
- **hi_clean**  said: “मेरा इंटरनेट आज सुबह से नहीं चल रहा है। पाँच सौ रुपये से कम में कौन से प्लान हैं?”  
  heard: “मेरा इंटरनेट आज सुबह से नहीं चल रहा है। 500 रुपये से कम में कौन से प्लान हैं?”
- **hi_interrupt**  said: “मुझे आपके सारे प्लान के बारे में विस्तार से बताइए। रुकिए, बस सबसे सस्ता प्लान बताइए।”  
  heard: “मुझे आपके सारे प्लान के बारे में विस्तार से बताइए। रुकिए, बस सबसे सस्ता प्लान बताइए।”
- **hi_noisy**  said: “मेरा इंटरनेट आज सुबह से नहीं चल रहा है। पाँच सौ रुपये से कम में कौन से प्लान हैं?”  
  heard: “मेरा इंटरनेट आज सुबह से नहीं चल रहा है। 500 रुपये से कम में कौन से प्लान हैं?”
- **mr_clean**  said: “माझे इंटरनेट आज सकाळपासून चालत नाही. पाचशे रुपयांपेक्षा कमी किमतीचे कोणते प्लॅन आहेत?”  
  heard: “माझे इंटरनेट आज सकाळपासून चालत नाही। ₹500 पेक्षा कमी किमतीचे कोणते प्लॅन आहे?”
- **mr_noisy**  said: “माझे इंटरनेट आज सकाळपासून चालत नाही. पाचशे रुपयांपेक्षा कमी किमतीचे कोणते प्लॅन आहेत?”  
  heard: “Mazhe internet. नेट आज सकाळपासून चालत नाही. ₹500 पेक्षा कमी किमती. टीचे कोणते प्लॅन आहे?”
- **mr_out_of_scope**  said: “काल क्रिकेट सामन्यात कोण जिंकले?”  
  heard: “त्यात कोण जिंकले?”

Raw API responses: `raw/`. Browser logs: `calls/`. SQL: `results.sqlite` (see `queries.sql`).
