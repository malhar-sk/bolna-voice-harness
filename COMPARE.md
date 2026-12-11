# Before / after: start the call in the caller's language

Change: the web-call session is minted with `agent_data: {"language": "hi" | "mr"}` (documented on Bolna's Web Call SDK page) instead of letting the agent start in English and switch. Same agent, same caller audio.

Before: runs/run1, runs/before_b. After: runs/after_a, runs/after_b. Scenarios: hi_clean, hi_interrupt, hi_noisy, mr_clean, mr_noisy, mr_out_of_scope.

| metric | before | after |
|---|---|---|
| calls | 12 | 12 |
| calls with a mid-call language switch | 12 | 0 |
| replies cancelled for a switch | 12 | 0 |
| first turn: transcript → LLM start, median ms | 595 | 2 |
| first turn: caller stops → agent speaks, median ms | 2025 | 1414 |
| all turns: caller stops → agent speaks, p50 ms | 1904 | 1479 |
| turns measured | 24 | 23 |
| first reply in the caller's language | 10/11 | 10/10 |
| all replies in the caller's language | 20/22 | 21/21 |
| word error rate, mean | 0.202 | 0.099 |
| calls with a sentence cut in two (ASR log) | 5 | 6 |
| calls whose last answer is missing from the transcript | 2 | 1 |
