"""مُذاكِر — slides module (phase 2a).

FastAPI router that turns an already-analyzed lesson into an Arabic RTL slide
deck (pptx) plus a JSON outline the app can preview.

    import slides
    app.include_router(slides.router, prefix="/api/slides")

Routes (relative to the mount prefix):
    POST   /{lesson_id}              -> 202 {"job_id": ...}      start a job
    GET    /{job_id}                 -> {"status": ..., "url": ..., "slides": [...]}
    GET    /{job_id}/file.pptx       -> the deck itself (?download=1 attaches it)
    GET    /assets/slides.js         -> UI tab script
    POST   /lessons/{lesson_id}      -> {"ok": true}             register lesson JSON
    GET    /health                   -> {"ok": true, ...}

The deck is built from the lesson analysis we already have (title, summary,
explanation, key terms, quiz, mind map), so a job takes a second or two and
needs no network. Jobs live in memory; a restarted host regenerates.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.util import Emu, Pt

# ----------------------------------------------------------------- config ----
OUT_DIR = Path(os.environ.get("MUZAKIR_SLIDES_DIR") or (Path(tempfile.gettempdir()) / "muzakir-slides"))
LESSON_DIR = os.environ.get("MUZAKIR_LESSON_DIR", "").strip()
JOB_TTL = int(os.environ.get("MUZAKIR_JOB_TTL", str(6 * 3600)))
WORKERS = max(1, int(os.environ.get("MUZAKIR_WORKERS", "1")))
MAX_SUMMARY_SLIDES = int(os.environ.get("MUZAKIR_MAX_SUMMARY_SLIDES", "3"))
MAX_EXPLAIN_SLIDES = int(os.environ.get("MUZAKIR_MAX_EXPLAIN_SLIDES", "4"))
MAX_QUIZ_SLIDES = int(os.environ.get("MUZAKIR_MAX_QUIZ_SLIDES", "4"))

router = APIRouter()
_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}
_LESSONS: dict[str, dict] = {}
_POOL = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="muzakir-slides")

_SAFE = re.compile(r"[^A-Za-z0-9_\-.]+")

# palette — the app's v1 indigo
INK = RGBColor(0x1B, 0x1B, 0x2F)
MUTED = RGBColor(0x5B, 0x5B, 0x73)
BRAND = RGBColor(0x4F, 0x46, 0xE5)
SOFT = RGBColor(0xF6, 0xF5, 0xFB)
LINE = RGBColor(0xE4, 0xE1, 0xF5)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
FONT = "Cairo"

W, H = Emu(12192000), Emu(6858000)          # 16:9


def _safe(lesson_id: str) -> str:
    return _SAFE.sub("_", str(lesson_id))[:80] or "lesson"


# ---------------------------------------------------------------- lessons ----
class LessonNotFound(Exception):
    pass


def register_lesson(lesson_id: str, lesson: dict) -> None:
    with _LOCK:
        _LESSONS[str(lesson_id)] = lesson


def load_lesson(lesson_id: str) -> dict:
    lid = str(lesson_id)
    with _LOCK:
        if lid in _LESSONS:
            return _LESSONS[lid]
    dirs = [Path(LESSON_DIR)] if LESSON_DIR else []
    dirs.append(BASE / "data" / "lessons")
    for d in dirs:
        for cand in (d / f"{_safe(lid)}.json", d / f"{lid}.json"):
            if cand.is_file():
                with open(cand, encoding="utf-8") as fh:
                    import json
                    return json.load(fh)
    raise LessonNotFound(f"no lesson data for {lid}")


# ----------------------------------------------------------- deck outline ----
def _clean(text: str, limit: int = 0) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if limit and len(t) > limit:
        cut = t[:limit]
        if " " in cut:
            cut = cut[: cut.rfind(" ")]
        t = cut.rstrip("،,;:") + "…"
    return t


def _sentences(body: str, limit: int = 4, each: int = 150) -> list[str]:
    parts = [p.strip() for p in re.split(r"(?<=[.!?؟])\s+|\n+", str(body or "")) if p.strip()]
    if not parts:
        return []
    if len(parts) == 1:
        # one long sentence: split on Arabic commas so the slide is readable
        parts = [p.strip() for p in re.split(r"[،,]\s*", parts[0]) if len(p.strip()) > 12]
    return [_clean(p, each) for p in parts[:limit] if _clean(p)]


def build_outline(lesson: dict) -> list[dict]:
    """Deterministic deck outline from the analysis we already produced."""
    title = _clean(lesson.get("title"), 90) or "درس من غير عنوان"
    summary = [s for s in (_clean(x, 170) for x in (lesson.get("summary") or [])) if s]
    expl = [e for e in (lesson.get("explanation") or []) if isinstance(e, dict)]
    terms = [t for t in (lesson.get("key_terms") or [])
             if isinstance(t, dict) and _clean(t.get("term"))]
    quiz = [q for q in (lesson.get("quiz") or []) if isinstance(q, dict) and _clean(q.get("question"))]
    mm = lesson.get("mindmap") if isinstance(lesson.get("mindmap"), dict) else {}

    slides: list[dict] = [{"kind": "title", "title": title, "subtitle": "عرض تقديمي سريع"}]

    # agenda
    parts = []
    if summary:
        parts.append("أهم النقاط")
    for e in expl[:MAX_EXPLAIN_SLIDES]:
        h = _clean(e.get("heading"), 60)
        if h and h != "شرح":
            parts.append(h)
    if terms:
        parts.append("مصطلحات مهمة")
    if quiz:
        parts.append("كويز سريع")
    if mm.get("children"):
        parts.append("خريطة الدرس")
    if len(parts) > 1:
        slides.append({"kind": "bullets", "title": "إيه اللي هنشوفه", "bullets": parts[:7]})

    # summary, 3 per slide
    for i in range(0, min(len(summary), MAX_SUMMARY_SLIDES * 3), 3):
        chunk = summary[i:i + 3]
        slides.append({"kind": "bullets",
                       "title": "أهم النقاط" if i == 0 else "أهم النقاط (تكملة)",
                       "bullets": chunk})

    # explanation, one slide each
    for e in expl[:MAX_EXPLAIN_SLIDES]:
        head = _clean(e.get("heading"), 70) or "شرح"
        bullets = _sentences(e.get("body"), limit=4)
        if bullets:
            slides.append({"kind": "bullets", "title": head, "bullets": bullets})

    # key terms, 4 per slide
    for i in range(0, len(terms), 4):
        chunk = [(_clean(t.get("term"), 40), _clean(t.get("meaning"), 120)) for t in terms[i:i + 4]]
        slides.append({"kind": "terms",
                       "title": "مصطلحات مهمة" if i == 0 else "مصطلحات (تكملة)",
                       "terms": chunk})

    # quiz, one question per slide
    for q in quiz[:MAX_QUIZ_SLIDES]:
        opts = [_clean(o, 90) for o in (q.get("options") or []) if _clean(o)]
        if len(opts) < 2:
            continue
        try:
            ci = int(q.get("correct_index", 0))
        except Exception:  # noqa: BLE001
            ci = 0
        slides.append({"kind": "quiz", "title": "سؤال سريع",
                       "question": _clean(q.get("question"), 170),
                       "options": opts[:4],
                       "answer": opts[ci] if 0 <= ci < len(opts) else opts[0],
                       "note": _clean(q.get("explanation"), 140)})

    # mind map outline
    kids = mm.get("children") or []
    if kids:
        bullets = []
        for b in kids[:5]:
            if not isinstance(b, dict):
                continue
            t = _clean(b.get("title"), 55)
            if not t:
                continue
            sub = [_clean(k.get("title"), 40) for k in (b.get("children") or [])[:2]
                   if isinstance(k, dict) and _clean(k.get("title"))]
            line = f"{t}: {'، '.join(sub)}" if sub else t
            bullets.append(_clean(line, 120))
        if bullets:
            slides.append({"kind": "bullets", "title": _clean(mm.get("title"), 70) or "خريطة الدرس",
                           "bullets": bullets})

    slides.append({"kind": "end", "title": "خلّصنا الدرس",
                   "subtitle": "راجع السلايدات قبل الامتحان، وبالتوفيق"})
    return slides


# ---------------------------------------------------------------- pptx ----
def _rtl(p) -> None:
    pPr = p._p.get_or_add_pPr()
    pPr.set("rtl", "1")
    p.alignment = PP_ALIGN.RIGHT


def _style(run, size: int, bold: bool = False, color: RGBColor = INK) -> None:
    f = run.font
    f.size = Pt(size)
    f.bold = bold
    f.color.rgb = color
    f.name = FONT
    rPr = run._r.get_or_add_rPr()
    for tag in ("a:latin", "a:cs"):
        el = rPr.find("{http://schemas.openxmlformats.org/drawingml/2006/main}" + tag.split(":")[1])
        if el is None:
            from pptx.oxml.ns import qn
            el = rPr.makeelement(qn(tag), {})
            rPr.append(el)
        el.set("typeface", FONT)


def _textbox(slide, x, y, w, h, *, anchor_top=True):
    box = slide.shapes.add_textbox(Emu(x), Emu(y), Emu(w), Emu(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = Emu(0)
    tf.margin_top = tf.margin_bottom = Emu(0)
    return tf


def _rect(slide, x, y, w, h, color: RGBColor):
    from pptx.enum.shapes import MSO_SHAPE
    shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Emu(x), Emu(y), Emu(w), Emu(h))
    shp.adjustments[0] = 0.12
    shp.fill.solid()
    shp.fill.fore_color.rgb = color
    shp.line.fill.background()
    shp.shadow.inherit = False
    return shp


def _blank(prs):
    return prs.slides.add_slide(prs.slide_layouts[6])


def _chrome(slide, prs, index: int, total: int, title: str = "") -> None:
    """Background, accent bar, wordmark, title, footer page number."""
    bg = slide.background.fill
    bg.solid()
    bg.fore_color.rgb = WHITE
    # side accent (right edge, RTL reading starts there)
    bar = slide.shapes.add_shape(1, Emu(W - Emu(180000)), Emu(0), Emu(180000), H)
    bar.fill.solid()
    bar.fill.fore_color.rgb = BRAND
    bar.line.fill.background()
    bar.shadow.inherit = False
    # wordmark
    tf = _textbox(slide, Emu(560000), Emu(300000), Emu(3000000), Emu(400000))
    p = tf.paragraphs[0]
    _rtl(p)
    _style(p.add_run(), 14, True, BRAND)
    p.runs[0].text = "مُذاكِر"
    if title:
        tf2 = _textbox(slide, Emu(560000), Emu(760000), Emu(10500000), Emu(1100000))
        p2 = tf2.paragraphs[0]
        _rtl(p2)
        r = p2.add_run()
        r.text = title
        _style(r, 34, True, INK)
    # footer
    tf3 = _textbox(slide, Emu(560000), Emu(6280000), Emu(3000000), Emu(320000))
    p3 = tf3.paragraphs[0]
    p3._p.get_or_add_pPr().set("rtl", "0")
    p3.alignment = PP_ALIGN.LEFT
    r3 = p3.add_run()
    r3.text = f"{index} / {total}"
    _style(r3, 12, False, MUTED)


def _bullets(slide, items: list[str], top: int = 2000000, size: int = 0, gap: int = 150000) -> None:
    n = len(items)
    size = size or (23 if n <= 3 else 20 if n == 4 else 18)
    tf = _textbox(slide, Emu(560000), Emu(top), Emu(10400000), Emu(3900000))
    first = True
    for it in items:
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        _rtl(p)
        p.space_after = Pt(14)
        dot = p.add_run()
        dot.text = "●  "
        _style(dot, size - 8, False, BRAND)
        r = p.add_run()
        r.text = it
        _style(r, size, False, INK)


def render_pptx(outline: list[dict], path: Path, *, title: str) -> int:
    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H
    total = len(outline)

    for i, s in enumerate(outline, start=1):
        slide = _blank(prs)
        kind = s.get("kind")
        if kind == "title":
            bg = slide.background.fill
            bg.solid()
            bg.fore_color.rgb = SOFT
            band = slide.shapes.add_shape(1, Emu(0), Emu(0), W, Emu(260000))
            band.fill.solid()
            band.fill.fore_color.rgb = BRAND
            band.line.fill.background()
            band.shadow.inherit = False
            tf = _textbox(slide, Emu(760000), Emu(2300000), Emu(10600000), Emu(1600000))
            p = tf.paragraphs[0]
            _rtl(p)
            r = p.add_run()
            r.text = s.get("title", "")
            _style(r, 44, True, INK)
            tf2 = _textbox(slide, Emu(760000), Emu(3900000), Emu(10600000), Emu(700000))
            p2 = tf2.paragraphs[0]
            _rtl(p2)
            r2 = p2.add_run()
            r2.text = s.get("subtitle", "")
            _style(r2, 20, False, MUTED)
            tf3 = _textbox(slide, Emu(760000), Emu(5900000), Emu(10600000), Emu(400000))
            p3 = tf3.paragraphs[0]
            _rtl(p3)
            r3 = p3.add_run()
            r3.text = "مُذاكِر — مذاكرتك بقت أسهل"
            _style(r3, 13, True, BRAND)
        elif kind == "end":
            bg = slide.background.fill
            bg.solid()
            bg.fore_color.rgb = SOFT
            tf = _textbox(slide, Emu(760000), Emu(2600000), Emu(10600000), Emu(1200000))
            p = tf.paragraphs[0]
            _rtl(p)
            r = p.add_run()
            r.text = s.get("title", "")
            _style(r, 40, True, BRAND)
            tf2 = _textbox(slide, Emu(760000), Emu(3900000), Emu(10600000), Emu(700000))
            p2 = tf2.paragraphs[0]
            _rtl(p2)
            r2 = p2.add_run()
            r2.text = s.get("subtitle", "")
            _style(r2, 20, False, MUTED)
        elif kind == "terms":
            _chrome(slide, prs, i, total, s.get("title", ""))
            top = 2000000
            for term, meaning in s.get("terms", []):
                card = _rect(slide, Emu(560000), Emu(top), Emu(10400000), Emu(900000), SOFT)
                card.line.color.rgb = LINE
                card.line.width = Pt(1)
                tf = _textbox(slide, Emu(760000), Emu(top + 130000), Emu(10000000), Emu(660000))
                p = tf.paragraphs[0]
                _rtl(p)
                r = p.add_run()
                r.text = term
                _style(r, 19, True, BRAND)
                r2 = p.add_run()
                r2.text = "   " + meaning
                _style(r2, 16, False, INK)
                top += 990000
        elif kind == "quiz":
            _chrome(slide, prs, i, total, s.get("title", ""))
            tf = _textbox(slide, Emu(560000), Emu(1780000), Emu(10400000), Emu(820000))
            p = tf.paragraphs[0]
            _rtl(p)
            r = p.add_run()
            r.text = s.get("question", "")
            _style(r, 24, True, INK)
            top = 2620000
            for o in s.get("options", []):
                card = _rect(slide, Emu(560000), Emu(top), Emu(10400000), Emu(580000), SOFT)
                card.line.color.rgb = LINE
                card.line.width = Pt(1)
                tf2 = _textbox(slide, Emu(760000), Emu(top + 110000), Emu(10000000), Emu(400000))
                p2 = tf2.paragraphs[0]
                _rtl(p2)
                r2 = p2.add_run()
                r2.text = o
                _style(r2, 17, False, INK)
                top += 640000
            tf3 = _textbox(slide, Emu(560000), Emu(5320000), Emu(10400000), Emu(700000))
            p3 = tf3.paragraphs[0]
            _rtl(p3)
            r3 = p3.add_run()
            r3.text = "الإجابة: " + _clean(s.get("answer", ""), 80)
            _style(r3, 15, True, BRAND)
        else:
            _chrome(slide, prs, i, total, s.get("title", ""))
            _bullets(slide, s.get("bullets", []))

    prs.core_properties.title = title
    prs.core_properties.author = "مُذاكِر"
    prs.core_properties.language = "ar-EG"
    path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(path))
    return total


# ------------------------------------------------------------------- jobs ----
def _job_public(job: dict) -> dict:
    return {
        "status": job["status"],
        "url": job.get("url"),
        "job_id": job["id"],
        "lesson_id": job["lesson_id"],
        "progress": job.get("progress", 0),
        "stage": job.get("stage", ""),
        "error": job.get("error"),
        "count": job.get("count"),
        "size": job.get("size"),
        "title": job.get("title"),
        "slides": job.get("slides") or [],
        "created_at": job["created"],
    }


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
                if v.get("workdir"):
                    shutil.rmtree(v["workdir"], ignore_errors=True)
            except Exception:
                pass


def _build(job: dict) -> None:
    job_id = job["id"]
    workdir = OUT_DIR / job_id
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        _set(job, status="running", stage="ترتيب السلايدات", progress=15)
        lesson = job["lesson"]
        outline = build_outline(lesson)
        _set(job, count=len(outline), slides=outline, progress=45)
        _set(job, stage="تجهيز العرض")
        out = workdir / "slides.pptx"
        count = render_pptx(outline, out, title=_clean(lesson.get("title"), 80) or "درس")
        _set(job, status="done", stage="تم", progress=100, path=str(out),
             count=count, size=out.stat().st_size, finished=time.time(),
             title=_clean(lesson.get("title"), 80))
    except Exception as exc:  # noqa: BLE001
        _set(job, status="error", stage="فشل", finished=time.time(),
             error=f"{type(exc).__name__}: {exc}")


def start_job(lesson_id: str, lesson: dict) -> dict:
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
            "url": None,
        }
        _JOBS[job["id"]] = job
    _POOL.submit(_build, job)
    return job


# ----------------------------------------------------------------- routes ----
@router.get("/health")
def health() -> dict:
    return {"ok": True, "out_dir": str(OUT_DIR), "jobs": len(_JOBS), "engine": "python-pptx"}


@router.post("/lessons/{lesson_id}")
async def put_lesson(lesson_id: str, request: Request) -> dict:
    try:
        payload = await request.json()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"invalid JSON body: {exc}") from exc
    if isinstance(payload, dict) and isinstance(payload.get("lesson"), dict):
        payload = payload["lesson"]
    if not isinstance(payload, dict):
        raise HTTPException(400, "lesson must be a JSON object")
    register_lesson(lesson_id, payload)
    return {"ok": True, "lesson_id": lesson_id, "keys": sorted(payload.keys())}


@router.get("/assets/slides.js")
def slides_js() -> Response:
    path = BASE / "static" / "slides.js"
    if not path.is_file():
        raise HTTPException(404, "slides.js missing")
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
    except Exception:  # noqa: BLE001
        body = None
    if isinstance(body, dict):
        payload = body.get("lesson", body.get("data")) if ("lesson" in body or "data" in body) else None
        if isinstance(payload, dict):
            register_lesson(lesson_id, payload)
    try:
        lesson = load_lesson(lesson_id)
    except LessonNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    job = start_job(str(lesson_id), lesson)
    return JSONResponse(status_code=202, content={
        "job_id": job["id"],
        "status": job["status"],
        "lesson_id": str(lesson_id),
        "poll_url": f"/api/slides/{job['id']}",
    })


@router.get("/{job_id}")
def status(job_id: str) -> dict:
    _reap()
    with _LOCK:
        job = _JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "job not found (the host may have restarted; start it again)")
    if job["status"] == "done" and not job.get("url"):
        job["url"] = f"/api/slides/{job_id}/file.pptx"
    return _job_public(job)


@router.get("/{job_id}/file.pptx", name="slides_file")
def slides_file(job_id: str, download: int = 0):
    with _LOCK:
        job = _JOBS.get(job_id)
    if not job or job["status"] != "done" or not job.get("path"):
        raise HTTPException(404, "deck not ready")
    path = Path(job["path"])
    if not path.is_file():
        raise HTTPException(410, "deck expired; start the job again")
    media = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    if download:
        name = f"سلايدات-{_safe(job.get('title') or job['lesson_id'])}.pptx"
        return FileResponse(path, media_type=media, filename=name)
    return FileResponse(path, media_type=media)


@router.delete("/{job_id}")
def cancel(job_id: str) -> dict:
    with _LOCK:
        job = _JOBS.pop(job_id, None)
    if job and job.get("workdir"):
        shutil.rmtree(job["workdir"], ignore_errors=True)
    return {"deleted": bool(job)}
