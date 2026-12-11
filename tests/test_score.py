from harness.score import cer, client_turn_latencies, detect_lang, normalize, percentile, server_turn_latencies, wer


def test_normalize_drops_punctuation_and_danda_keeps_matras():
    assert normalize("मेरा इंटरनेट नहीं चल रहा है।") == "मेरा इंटरनेट नहीं चल रहा है"
    assert normalize("Hello, World!") == "hello world"


def test_wer_basic():
    assert wer("a b c d", "a b c d") == 0
    assert wer("a b c d", "a x c") == 0.5  # one substitution, one deletion
    assert wer("", "") == 0 and wer("", "x") == 1


def test_wer_devanagari_and_cer():
    ref = "मेरा इंटरनेट आज सुबह से नहीं चल रहा है।"
    assert wer(ref, "मेरा इंटरनेट आज सुबह से नहीं चल रहा है") == 0
    assert 0 < cer(ref, "मेरा इंटरनेट आज सुबह से नही चल रहा है") < 0.05  # one missing nasal mark


def test_detect_lang():
    assert detect_lang("My internet has not been working") == "en"
    assert detect_lang("मेरा इंटरनेट आज सुबह से नहीं चल रहा है") == "hi"
    assert detect_lang("माझे इंटरनेट आज सकाळपासून चालत नाही") == "mr"
    assert detect_lang("तुमच्या समस्येबद्दल मला माफ करा, मी मदत करतो") == "mr"
    assert detect_lang("आपकी समस्या के लिए खेद है, मैं मदद करता हूँ") == "hi"
    assert detect_lang("") == "unknown"


def test_percentile_nearest_rank():
    assert percentile([], 50) is None
    assert percentile([100, 200, 300, 400], 50) == 200
    assert percentile([100, 200, 300, 400], 95) == 400
    assert percentile([5, None, 1], 50) == 1


def test_server_latency_sums_consecutive_segments_and_skips_incomplete():
    dbg = {"progression": {"turns": [
        {"turn_id": 0, "agent_speech_to_tts_start_ms": 300},
        {"turn_id": 1, "asr_end_to_user_end_ms": 400, "llm_start_to_asr_end_ms": 10, "tts_start_to_llm_start_ms": 500,
         "agent_speech_to_tts_start_ms": 200, "llm_duration_ms": 900}]}}
    t = server_turn_latencies(dbg)
    assert t[0]["total_ms"] is None and t[1]["total_ms"] == 1110


def test_client_latency_next_onset_after_clip():
    log = {"onsets": [100, 5000, 9000], "turns": [{"index": 0, "end_ms": 4000}, {"index": 1, "end_ms": 9500}]}
    assert [c["latency_ms"] for c in client_turn_latencies(log)] == [1000, None]
