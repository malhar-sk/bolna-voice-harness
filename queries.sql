-- Example analysis queries over runs/<stamp>/results.sqlite
--   sqlite3 runs/<stamp>/results.sqlite < queries.sql

-- 1. Transcription accuracy by language, clean vs noisy
SELECT lang, CASE noisy WHEN 1 THEN 'noisy 10dB' ELSE 'clean' END AS audio,
       ROUND(AVG(wer), 2) AS avg_wer, ROUND(AVG(cer), 2) AS avg_cer, COUNT(*) AS calls
FROM calls WHERE kind = 'normal' GROUP BY lang, noisy ORDER BY lang, noisy;

-- 2. Calls where the caller's words were heard in a different language than spoken
SELECT scenario, lang AS spoken, user_lang_heard AS heard_as, wer
FROM calls WHERE wer IS NOT NULL AND user_lang_heard NOT IN (lang, 'unknown');

-- 3. Agent replies not in the caller's language
SELECT c.scenario, c.lang AS caller_lang, m.lang AS reply_lang, m.text
FROM messages m JOIN calls c USING (scenario)
WHERE m.role = 'agent' AND m.lang <> c.lang AND c.kind <> 'silence';

-- 4. Where the time goes in slow turns (caller end-of-speech to agent speech > 1.5 s)
SELECT scenario, turn_id, total_ms, asr_end_to_user_end_ms AS asr_endpoint, tts_start_to_llm_start_ms AS llm_first_token,
       agent_speech_to_tts_start_ms AS tts_first_audio
FROM turns WHERE total_ms > 1500 ORDER BY total_ms DESC;

-- 5. Average share of each latency segment over all complete turns
SELECT ROUND(AVG(asr_end_to_user_end_ms)) AS asr_endpoint_ms, ROUND(AVG(llm_start_to_asr_end_ms)) AS handoff_ms,
       ROUND(AVG(tts_start_to_llm_start_ms)) AS llm_first_token_ms, ROUND(AVG(agent_speech_to_tts_start_ms)) AS tts_ms,
       ROUND(AVG(total_ms)) AS total_ms, COUNT(*) AS turns
FROM turns WHERE total_ms IS NOT NULL;
