"""مُذاكِر — explainer-video module (phase 2b).

FastAPI router that turns an already-analyzed lesson into a short animated
Arabic explainer video (mp4).

    import video
    app.include_router(video.router, prefix="/api/video")

Routes (relative to the mount prefix):
    POST   /{lesson_id}            -> {"job_id": ...}            start a job
    GET    /{job_id}               -> {"status": ..., "url": ...} poll
    GET    /{job_id}/file.mp4      -> the mp4 itself
    GET    /assets/video.js        -> optional UI tab script
    POST   /lessons/{lesson_id}    -> {"ok": true}               register lesson JSON
    GET    /health                 -> {"ok": true, ...}

Nothing important is written outside MUZAKIR_VIDEO_DIR (a temp dir by default);
jobs and lessons live in memory and a restarted host simply regenerates.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import media          # noqa: E402
import render         # noqa: E402
import script_builder  # noqa: E402
import speech         # noqa: E402

# ----------------------------------------------------------------- config ----
OUT_DIR = Path(os.environ.get("MUZAKIR_VIDEO_DIR") or (Path(tempfile.gettempdir()) / "muzakir-video"))
LESSON_DIR = os.environ.get("MUZAKIR_LESSON_DIR", "").strip()
LESSON_API = os.environ.get("MUZAKIR_LESSON_API", "").strip()   # e.g. http://127.0.0.1:8000/api/lessons/{lesson_id}
JOB_TTL = int(os.environ.get("MUZAKIR_JOB_TTL", str(6 * 3600)))
WORKERS = max(1, int(os.environ.get("MUZAKIR_WORKERS", "1")))
MAX_SECTIONS = int(os.environ.get("MUZAKIR_MAX_SECTIONS", "8"))
VOICE = os.environ.get("MUZAKIR_VOICE") or speech.DEFAULT_VOICE
LEAD_IN, TAIL = 0.35, 0.45       # silence around each narration line

router = APIRouter()
_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}
_LESSONS: dict[str, dict] = {}
_POOL = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="muzakir-video")

_SAFE = re.compile(r"[^A-Za-z0-9_\-.]+")


def _safe(lesson_id: str) -> str:
    return _SAFE.sub("_", str(lesson_id))[:80] or "lesson"


# ---------------------------------------------------------------- lessons ----
class LessonNotFound(Exception):
    pass


def register_lesson(lesson_id: str, lesson: dict) -> None:
    with _LOCK:
        _LESSONS[str(lesson_id)] = lesson


def load_lesson(lesson_id: str) -> dict:
    """In-memory registry -> MUZAKIR_LESSON_DIR json -> MUZAKIR_LESSON_API."""
    lid = str(lesson_id)
    with _LOCK:
        if lid in _LESSONS:
            return _LESSONS[lid]

    dirs = [Path(LESSON_DIR)] if LESSON_DIR else []
    dirs.append(BASE / "data" / "lessons")
    for d in dirs:
        for cand in (d / f"{_safe(lid)}.json", d / f"{lid}.json"):
            if cand.is_file():
                with cand.open(encoding="utf-8") as fh:
                    return json.load(fh)

    if LESSON_API:
        import urllib.request
        url = LESSON_API.replace("{lesson_id}", lid)
        try:
            with urllib.request.urlopen(url, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise LessonNotFound(f"lesson API failed for {lid}: {exc}") from exc
    raise LessonNotFound(f"no lesson data for {lid}")


# ------------------------------------------------------------------- jobs ----
def _job_public(job: dict, request: Request | None = None) -> dict:
    out = {
        "status": job["status"],
        "url": job.get("url"),
        "job_id": job["id"],
        "lesson_id": job["lesson_id"],
        "progress": job.get("progress", 0),
        "stage": job.get("stage", ""),
        "error": job.get("error"),
        "warnings": job.get("warnings", []),
        "duration": job.get("duration"),
        "size": job.get("size"),
        "scenes": job.get("scenes"),
        "created_at": job["created"],
    }
    return out


def _file_url(request: Request, job_id: str) -> str:
    try:
        return urlsplit(str(request.url_for("video_file", job_id=job_id))).path
    except Exception:
        return f"{request.scope.get('root_path', '')}/{job_id}/file.mp4"


def _set(job: dict, **kw) -> None:
    with _LOCK:
        job.update(kw)


def _reap() -> None:
    now = time.time()
    with _LOCK:
        dead = [j for j, v in _JOBS.items()
                if v["status"] in ("done", "error") and now - v.get("finished", now) > JOB_TTL]
        for j in dead:
            v = _JOBS.pop(j)
            try:
                if v.get("path"):
                    Path(v["path"]).unlink(missing_ok=True)
                if v.get("workdir"):
                    import shutil
                    shutil.rmtree(v["workdir"], ignore_errors=True)
            except Exception:
                pass


# --------------------------------------------------------------- pipeline ----
def _build(job: dict) -> None:
    job_id = job["id"]
    workdir = OUT_DIR / job_id
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        _set(job, status="running", stage="تحليل الدرس", progress=4)
        lesson = script_builder.normalize_lesson(job["lesson"])
        scenes = script_builder.build_scenes(lesson, max_sections=MAX_SECTIONS)
        _set(job, scenes=len(scenes), stage="تجهيز الصوت", progress=8)

        warnings: list[str] = []
        audio: list[tuple[Path, float, float]] = []   # (wav, speech duration, scene duration)
        for i, sc in enumerate(scenes):
            wav = workdir / f"voice_{i:02d}.wav"
            dur, warn = speech.synthesize(sc["narration"], wav, voice=VOICE)
            warnings += warn
            audio.append((wav, dur, LEAD_IN + dur + TAIL))
            _set(job, progress=8 + int(34 * (i + 1) / len(scenes)))

        durations = [a[2] for a in audio]
        starts, total = media.timeline(durations)
        _set(job, stage="رسم المشاهد", progress=44)

        clips: list[Path] = []
        for i, sc in enumerate(scenes):
            layers = render.render_scene(sc, i, len(scenes), workdir)
            clip = workdir / f"clip_{i:02d}.mp4"
            media.render_clip(layers, durations[i], clip, index=i)
            clips.append(clip)
            _set(job, progress=44 + int(34 * (i + 1) / len(scenes)))

        _set(job, stage="تجميع الفيديو", progress=80)
        silent = workdir / "video_only.mp4"
        media.assemble_video(clips, durations, silent)

        _set(job, stage="تركيب الصوت", progress=88)
        entries = [(audio[i][0], starts[i] + LEAD_IN) for i in range(len(scenes))]
        track = workdir / "voice.wav"
        media.assemble_audio(entries, total, track)

        out = workdir / "video.mp4"
        media.mux(silent, track, out)
        info = media.probe(out)

        _set(job, status="done", stage="تم", progress=100, path=str(out),
             duration=round(info.get("duration", total), 2), size=info.get("size", 0),
             warnings=warnings, finished=time.time(),
             meta={"video": info, "scenes": len(scenes)})
        silent.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001 - surface any failure to the poller
        _set(job, status="error", stage="فشل", finished=time.time(),
             error=f"{type(exc).__name__}: {exc}")


def start_job(lesson_id: str, lesson: dict, request: Request) -> dict:
    _reap()
    with _LOCK:
        for j in _JOBS.values():
            if j["lesson_id"] == lesson_id and j["status"] in ("queued", "running"):
                return j
        job = {
            "id": uuid.uuid4().hex[:16],
            "lesson_id": lesson_id,
            "lesson": lesson,
            "status": "queued",
            "progress": 0,
            "stage": "في الانتظار",
            "created": time.time(),
            "warnings": [],
            "url": None,
        }
        _JOBS[job["id"]] = job
    _POOL.submit(_build, job)
    return job


# ----------------------------------------------------------------- routes ----
@router.get("/health")
def health() -> dict:
    return {
        "ok": True,
        "tts": speech.have_tts(),
        "ffmpeg": speech.ffmpeg_ok(),
        "voice": VOICE,
        "out_dir": str(OUT_DIR),
        "jobs": len(_JOBS),
    }


@router.post("/lessons/{lesson_id}")
async def put_lesson(lesson_id: str, request: Request) -> dict:
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(400, f"invalid JSON body: {exc}") from exc
    if isinstance(payload, dict) and "lesson" in payload and isinstance(payload["lesson"], dict):
        payload = payload["lesson"]
    if not isinstance(payload, dict):
        raise HTTPException(400, "lesson must be a JSON object")
    register_lesson(lesson_id, payload)
    return {"ok": True, "lesson_id": lesson_id, "keys": sorted(payload.keys())}


@router.get("/assets/video.js")
def video_js() -> Response:
    path = BASE / "static" / "video.js"
    if not path.is_file():
        raise HTTPException(404, "video.js missing")
    return Response(path.read_text(encoding="utf-8"),
                    media_type="application/javascript; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=300"})


@router.post("/{lesson_id}")
async def start(lesson_id: str, request: Request) -> JSONResponse:
    """Start a job. Body is optional: {"lesson": {...}} registers that lesson first."""
    body = None
    try:
        if int(request.headers.get("content-length") or 0) > 0:
            body = await request.json()
    except Exception:
        body = None
    if isinstance(body, dict):
        payload = body.get("lesson", body.get("data")) if "lesson" in body or "data" in body else None
        if isinstance(payload, dict):
            register_lesson(lesson_id, payload)

    try:
        lesson = load_lesson(lesson_id)
    except LessonNotFound as exc:
        raise HTTPException(404, str(exc)) from exc

    job = start_job(str(lesson_id), lesson, request)
    return JSONResponse(status_code=202, content={
        "job_id": job["id"],
        "status": job["status"],
        "lesson_id": str(lesson_id),
        "poll": _file_url(request, job["id"]).rsplit("/", 1)[0],
        "poll_url": _file_url(request, job["id"]).rsplit("/", 1)[0],
    })


@router.get("/{job_id}")
def status(job_id: str, request: Request) -> dict:
    _reap()
    with _LOCK:
        job = _JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "job not found (the host may have restarted; start it again)")
    if job["status"] == "done" and not job.get("url"):
        job["url"] = _file_url(request, job_id)
    return _job_public(job, request)


@router.get("/{job_id}/file.mp4", name="video_file")
def video_file(job_id: str, download: int = 0):
    with _LOCK:
        job = _JOBS.get(job_id)
    if not job or job["status"] != "done" or not job.get("path"):
        raise HTTPException(404, "video not ready")
    path = Path(job["path"])
    if not path.is_file():
        raise HTTPException(410, "video file expired; start the job again")
    headers = {"Cache-Control": "public, max-age=3600"}
    if download:
        return FileResponse(path, media_type="video/mp4",
                            filename=f"شرح-{_safe(job['lesson_id'])}.mp4", headers=headers)
    return FileResponse(path, media_type="video/mp4", headers=headers)


@router.delete("/{job_id}")
def cancel(job_id: str) -> dict:
    with _LOCK:
        job = _JOBS.pop(job_id, None)
    return {"deleted": bool(job)}


# --------------------------------------------------------------- dev demo ----
def demo_app():
    """Local harness: uvicorn video:demo_app --factory (or python video.py)."""
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse

    app = FastAPI(title="مُذاكِر video demo")
    app.include_router(router, prefix="/api/video")

    @app.get("/demo", response_class=HTMLResponse)
    def demo_page() -> str:
        page = BASE / "sample" / "demo.html"
        return page.read_text(encoding="utf-8") if page.is_file() else "<h1>demo.html missing</h1>"

    return app


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(demo_app(), host="127.0.0.1", port=int(os.environ.get("PORT", "8077")))
