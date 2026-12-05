"""مُذاكِر — Arabic AI study app, phase 1.

Upload a lesson (photo / PDF / pasted text) and get: Arabic summary,
simple explanation, a quiz, a mind map and an audio summary.
"""
import os
import re
import uuid
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

import extract
import llm
import tts
import fastllm  # noqa: F401  speed layer: patches llm/ocr at import

BASE = Path(__file__).parent
app = FastAPI(title="Muzakir")
import video  # explainer-video module (phase 2b)
app.include_router(video.router, prefix="/api/video")
import slides  # slides module (phase 2a)
app.include_router(slides.router, prefix="/api/slides")

LESSONS: dict[str, dict] = {}
MAX_LESSONS = 40


class TextIn(BaseModel):
    text: str


class AskIn(BaseModel):
    id: str
    question: str


def _video_shape(data: dict) -> dict:
    """Adapt our analysis shape to what the video module expects."""
    out = dict(data)
    quiz = []
    for q in data.get("quiz") or []:
        opts = q.get("options") or []
        i = q.get("correct_index")
        ans = opts[i] if isinstance(i, int) and 0 <= i < len(opts) else ""
        quiz.append({"question": q.get("question", ""), "options": opts, "answer": ans})
    out["quiz"] = quiz
    return out


def _remember(lesson_id: str, text: str, data: dict) -> None:
    LESSONS[lesson_id] = {"text": text, "data": data}
    try:
        video.register_lesson(lesson_id, _video_shape(data))
    except Exception:  # noqa: BLE001
        pass
    try:
        slides.register_lesson(lesson_id, data)
    except Exception:  # noqa: BLE001
        pass
    while len(LESSONS) > MAX_LESSONS:
        LESSONS.pop(next(iter(LESSONS)))


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "provider": llm.provider_name(),
        "vision": llm.has_vision(),
        "voice": tts.VOICE,
    }


@app.post("/api/lesson")
async def lesson(file: UploadFile = File(...)):
    data = await file.read()
    if len(data) > extract.MAX_BYTES:
        raise HTTPException(413, "الملف كبير أوي، خليه أقل من ٢٠ ميجا")
    try:
        text, meta = extract.from_file_meta(data, file.filename or "", file.content_type or "")
    except ValueError:
        raise HTTPException(413, "الملف كبير أوي، خليه أقل من ٢٠ ميجا")
    except RuntimeError as e:
        code = str(e)
        if code == "need_client_ocr":
            return JSONResponse(status_code=422, content={"code": "need_client_ocr"})
        if code == "scanned_pdf":
            return JSONResponse(status_code=422, content={"code": "scanned_pdf"})
        if code == "unsupported":
            raise HTTPException(415, "الملف ده مش مدعوم، ارفع صورة أو PDF")
        raise HTTPException(422, "مقدرتش أقرا نص من الملف ده، جرّب صورة أوضح")
    return {"text": text, "chars": len(text), "source": meta.get("source", ""),
            "ocr": meta if meta.get("source", "").endswith("ocr") else None}


@app.post("/api/analyze")
def analyze(payload: TextIn):
    text = (payload.text or "").strip()
    if len(text) < 40:
        raise HTTPException(422, "النص قصير أوي، ابعت الدرس كامل")
    try:
        data = llm.analyze(text)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"المحرك مش متاح دلوقتي، جرّب تاني بعد شوية ({str(e)[:80]})")
    if not data.get("summary") and not data.get("explanation"):
        raise HTTPException(502, "مقدرتش أطلع ملخص من النص ده، جرّب تاني")
    lesson_id = uuid.uuid4().hex[:12]
    _remember(lesson_id, text, data)
    return {"id": lesson_id, **data}


@app.post("/api/ask")
def ask(payload: AskIn):
    item = LESSONS.get(payload.id)
    if not item:
        raise HTTPException(404, "الدرس ده مش موجود، ارفعه تاني")
    q = (payload.question or "").strip()
    if len(q) < 3:
        raise HTTPException(422, "اكتب سؤالك")
    try:
        return {"answer": llm.ask(item["text"], q)}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"مش قادر أجاوب دلوقتي، جرّب تاني ({str(e)[:60]})")


@app.get("/api/audio/{lesson_id}")
def audio(lesson_id: str):
    item = LESSONS.get(lesson_id)
    if not item:
        raise HTTPException(404, "الدرس ده مش موجود")
    script = llm.audio_script(item["data"])
    try:
        path = tts.speech_path(script)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"الصوت مش متاح دلوقتي ({str(e)[:60]})")
    return FileResponse(path, media_type="audio/mpeg", filename=f"muzakir-{lesson_id}.mp3")


@app.get("/api/audio/{lesson_id}/script")
def audio_script(lesson_id: str):
    item = LESSONS.get(lesson_id)
    if not item:
        raise HTTPException(404, "الدرس ده مش موجود")
    return {"script": llm.audio_script(item["data"])}


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")


@app.get("/manifest.json")
def manifest():
    return {
        "name": "مذاكر",
        "short_name": "مذاكر",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#f6f5f0",
        "theme_color": "#0f766e",
        "lang": "ar",
        "dir": "rtl",
    }


from fastapi.staticfiles import StaticFiles
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
