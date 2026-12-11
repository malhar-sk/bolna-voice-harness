"""Generate the caller audio: one WAV per scripted turn, plus a noise bed for noisy scenarios.

SYNTHETIC SPEECH: the turns are spoken by Microsoft Edge neural voices through the free `edge-tts`
package (needs internet once; the WAVs are committed, so runs and tests do not need it again).
Noise is seeded pink noise, scaled so the speech-to-noise ratio is the scenario's `noise_snr_db`
(10 dB), measured as RMS of the speech samples above -40 dBFS versus RMS of the noise.

  python -m harness.make_audio            # writes audio/*.wav and audio/manifest.json
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

from harness.scenarios import SCENARIOS

ROOT = Path(__file__).resolve().parent.parent
AUDIO = ROOT / "audio"
SR = 48_000
VOICES = {"en": "en-IN-PrabhatNeural", "hi": "hi-IN-MadhurNeural", "mr": "mr-IN-ManoharNeural"}


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0


def write_wav(path: Path, x: np.ndarray) -> None:
    pcm = (np.clip(x, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())


def speech_rms(x: np.ndarray) -> float:
    """RMS over 20 ms frames louder than -40 dBFS, so pauses do not dilute the speech level."""
    frames = x[: len(x) // 960 * 960].reshape(-1, 960)
    rms = np.sqrt((frames ** 2).mean(axis=1))
    active = rms[rms > 10 ** (-40 / 20)]
    return float(np.sqrt((active ** 2).mean())) if active.size else 0.0


def pink_noise(n: int, seed: int) -> np.ndarray:
    """Pink (1/f) noise by shaping white noise in the frequency domain; unit RMS."""
    rng = np.random.default_rng(seed)
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / SR)
    f[0] = f[1]
    x = np.fft.irfft(spec / np.sqrt(f), n)
    return x / np.sqrt((x ** 2).mean())


def noise_for_snr(speech: np.ndarray, snr_db: float, seconds: float, seed: int = 7) -> np.ndarray:
    target = speech_rms(speech) / (10 ** (snr_db / 20))
    return pink_noise(int(seconds * SR), seed) * target


async def _tts(text: str, voice: str, out_mp3: Path) -> None:
    import edge_tts  # only needed when (re)generating audio
    await edge_tts.Communicate(text, voice).save(str(out_mp3))


def synth(text: str, lang: str, out: Path) -> None:
    with tempfile.TemporaryDirectory() as td:
        mp3 = Path(td) / "t.mp3"
        asyncio.run(_tts(text, VOICES[lang], mp3))
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(mp3), "-ac", "1", "-ar", str(SR), str(out)],
                       check=True)


def main() -> None:
    AUDIO.mkdir(exist_ok=True)
    manifest = {"note": "SYNTHETIC SPEECH (edge-tts) and seeded pink noise; see harness/make_audio.py",
                "sample_rate": SR, "voices": VOICES, "files": {}}
    for s in SCENARIOS:
        clips = []
        for i, t in enumerate(s.turns):
            # Noisy and clean variants share the same speech clip; only the noise bed differs.
            base = s.id.replace("_noisy", "_clean")
            out = AUDIO / f"{base}_t{i + 1}.wav"
            if not out.exists():
                synth(t.text, s.lang, out)
            clips.append(out)
        if s.noise_snr_db is not None:
            speech = np.concatenate([read_wav(c) for c in clips])
            bed = AUDIO / f"{s.id}_noise.wav"
            write_wav(bed, noise_for_snr(speech, s.noise_snr_db, seconds=20.0))
            clips.append(bed)
    for f in sorted(AUDIO.glob("*.wav")):
        manifest["files"][f.name] = {"seconds": round(len(read_wav(f)) / SR, 2),
                                     "sha256": hashlib.sha256(f.read_bytes()).hexdigest()}
    (AUDIO / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(manifest['files'])} files in {AUDIO}")


if __name__ == "__main__":
    main()
