"""Arabic voiceover via edge-tts (free Microsoft Edge neural voices)."""
from __future__ import annotations

import asyncio
import os
import time
import re
import shutil
import subprocess
from pathlib import Path

DEFAULT_VOICE = os.environ.get("MUZAKIR_VOICE", "ar-EG-SalmaNeural")
FALLBACK_VOICES = ("ar-EG-SalmaNeural", "ar-EG-ShakirNeural", "ar-SA-ZariyahNeural")
RATE = os.environ.get("MUZAKIR_VOICE_RATE", "-4%")

_TTS_CHARS = re.compile(r"[«»\"'`]")


def ffprobe_duration(path: str | Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=False)
    try:
        return float(out.stdout.strip())
    except (TypeError, ValueError):
        return 0.0


def _clean_for_speech(text: str) -> str:
    text = _TTS_CHARS.sub("", str(text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text


async def _speak(text: str, voice: str, out: Path) -> None:
    import edge_tts
    comm = edge_tts.Communicate(text, voice, rate=RATE)
    await comm.save(str(out))


def synthesize(text: str, out_wav: Path, voice: str | None = None,
               attempts: int = 3) -> tuple[float, list[str]]:
    """Render `text` to a 44.1 kHz stereo wav. Returns (duration, warnings)."""
    warnings: list[str] = []
    text = _clean_for_speech(text)
    out_wav = Path(out_wav)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    if not text:
        _silence(out_wav, 1.0)
        return 1.0, warnings

    voices = [voice] if voice else list(FALLBACK_VOICES)
    mp3 = out_wav.with_suffix(".mp3")
    last_err = ""
    best = 0.0
    for attempt in range(attempts):
        for v in voices:
            try:
                asyncio.run(_speak(text, v, mp3))
                if mp3.exists() and mp3.stat().st_size > 1200:
                    _to_wav(mp3, out_wav)
                    mp3.unlink(missing_ok=True)
                    dur = ffprobe_duration(out_wav)
                    need = len(text) / 18.0   # Arabic speech is roughly 8-12 chars/s
                    if dur >= max(0.4, need):
                        return dur, warnings
                    last_err = f"truncated audio {dur:.1f}s for {len(text)} chars"
                    best = max(best, dur)
                    continue
                last_err = "empty audio"
            except Exception as exc:  # network hiccup, throttling, voice retired
                last_err = f"{type(exc).__name__}: {exc}"
        time.sleep(1.2 * (attempt + 1))

    # Degraded but usable: silent scene long enough for the text, and a warning.
    est = max(2.5, min(14.0, len(text) / 13.0))
    warnings.append(f"voiceover failed for one scene ({last_err}); used {est:.1f}s of silence")
    _silence(out_wav, est)
    return est, warnings


def _silence(out_wav: Path, seconds: float) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                    "-i", "anullsrc=r=44100:cl=stereo", "-t", f"{seconds:.2f}",
                    "-c:a", "pcm_s16le", str(out_wav)], check=False)


def _to_wav(src: Path, dst: Path) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src),
                    "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(dst)],
                   check=False)


def have_tts() -> bool:
    try:
        import edge_tts  # noqa: F401
        return True
    except Exception:
        return False


def ffmpeg_ok() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
