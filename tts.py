"""Arabic speech for the audio summary (free Microsoft Edge neural voices)."""
import asyncio
import hashlib
import os
from pathlib import Path

import edge_tts

VOICE = os.getenv("TTS_VOICE", "ar-EG-SalmaNeural")
AUDIO_DIR = Path(os.getenv("AUDIO_DIR", "/tmp/muzakir-audio"))
AUDIO_DIR.mkdir(parents=True, exist_ok=True)


def _key(text: str) -> str:
    return hashlib.sha1((VOICE + "|" + text).encode("utf-8")).hexdigest()[:16]


async def _synth(text: str, path: Path) -> None:
    comm = edge_tts.Communicate(text, VOICE, rate="+0%")
    await comm.save(str(path))


def speech_path(text: str) -> Path:
    """Return a cached mp3 path for this text, generating it if needed."""
    text = text.strip()
    if not text:
        raise ValueError("empty text")
    path = AUDIO_DIR / f"{_key(text)}.mp3"
    if path.exists() and path.stat().st_size > 1000:
        return path
    tmp = path.with_suffix(".part.mp3")
    asyncio.run(_synth(text, tmp))
    if not tmp.exists() or tmp.stat().st_size < 1000:
        raise RuntimeError("tts failed")
    tmp.replace(path)
    return path
