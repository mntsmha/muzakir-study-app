"""Turn a structured lesson (their analysis step output) into a video scene list.

No language model is involved: everything here is deterministic templating over
the lesson data, so a job costs zero text-model calls.

Lesson shape expected (tolerant to aliases and missing fields):
    {title, summary[], explanation[{heading, body}], key_terms[{term, meaning}],
     quiz[], mindmap}
"""
from __future__ import annotations

import re

MAX_SECTIONS = 8          # explanation sections that make it into the video
BODY_CHARS = 210          # spoken/on-screen length per section
SUMMARY_ITEMS = 4
TERM_ITEMS = 4
QUIZ_ITEMS = 2


# ------------------------------------------------------------- normalise ----
def _txt(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for k in ("text", "title", "name", "label", "value", "body", "content"):
            if value.get(k):
                return _txt(value[k])
        return ""
    if isinstance(value, (list, tuple)):
        return " ".join(t for t in (_txt(v) for v in value) if t)
    return str(value)


def _list(value) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    return [value]


def _pick(d: dict, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, "", [], {}):
            return d[k]
    return default


def _first_sentences(text: str, limit: int) -> str:
    """Trim a paragraph to roughly `limit` chars on a sentence boundary."""
    text = re.sub(r"\s+", " ", _txt(text)).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in ("، ", ". ", "؛ ", "؟ ", "! "):
        idx = cut.rfind(sep)
        if idx > limit * 0.45:
            return cut[:idx + len(sep)].strip().rstrip("،؛ ") + "…"
    idx = cut.rfind(" ")
    return (cut[:idx] if idx > 0 else cut).strip() + "…"


def _sentence(text: str) -> str:
    text = re.sub(r"\s+", " ", _txt(text)).strip()
    if text and text[-1] not in ".!؟:":
        text += "."
    return text


def _chunks(seq, n):
    return [seq[i:i + n] for i in range(0, len(seq), n)]


def _strip_enum(text: str) -> str:
    return re.sub(r"^\s*(?:\d+[\.\)\-]|[أ-ي][\)\-]|[-•●])\s*", "", _txt(text)).strip()


def normalize_lesson(raw: dict) -> dict:
    raw = raw or {}
    lesson = {
        "title": _txt(_pick(raw, "title", "lesson_title", "name", default="الدرس")),
        "summary": [],
        "sections": [],
        "terms": [],
        "quiz": [],
        "mindmap": None,
    }
    for item in _list(_pick(raw, "summary", "summary_points", "overview", "key_points")):
        t = _strip_enum(_txt(item))
        if t:
            lesson["summary"].append(t)

    for item in _list(_pick(raw, "explanation", "sections", "content", "body")):
        if isinstance(item, dict):
            head = _txt(_pick(item, "heading", "title", "subheading", "name"))
            body = _txt(_pick(item, "body", "content", "text", "details"))
        else:
            head, body = "", _txt(item)
        if head or body:
            lesson["sections"].append({"heading": head or "تكملة الشرح", "body": body})

    for item in _list(_pick(raw, "key_terms", "terms", "keyterms", "glossary")):
        if isinstance(item, dict):
            term = _txt(_pick(item, "term", "name", "word", "key"))
            meaning = _txt(_pick(item, "meaning", "definition", "def", "explanation", "value"))
        else:
            term, meaning = _txt(item), ""
        if term:
            lesson["terms"].append((term, meaning))

    for item in _list(_pick(raw, "quiz", "questions", "quiz_questions")):
        if isinstance(item, dict):
            q = _txt(_pick(item, "question", "q", "prompt", "text"))
            a = _txt(_pick(item, "answer", "a", "correct", "correct_answer"))
            opts = _list(_pick(item, "options", "choices", "answers"))
            opts = [_txt(o) for o in opts if _txt(o)]
        else:
            q, a, opts = _txt(item), "", []
        if q:
            lesson["quiz"].append({"question": q, "answer": a, "options": opts})

    mm = _pick(raw, "mindmap", "mind_map", "concept_map")
    lesson["mindmap"] = _flatten_mindmap(mm)
    return lesson


def _flatten_mindmap(mm) -> dict | None:
    """Return {'root': str, 'branches': [str]} from whatever shape they send."""
    if not mm:
        return None
    if isinstance(mm, dict):
        root = _txt(_pick(mm, "root", "title", "name", "center", "label", "topic"))
        kids = _pick(mm, "children", "branches", "nodes", "items", "subtopics", default=[])
        branches = []
        for k in _list(kids):
            if isinstance(k, dict):
                label = _txt(_pick(k, "title", "name", "label", "text", "topic"))
                subs = [_txt(x) for x in _list(_pick(k, "children", "items", "nodes", default=[]))]
                subs = [s for s in subs if s][:2]
                branches.append(label if not subs else f"{label}: {'، '.join(subs)}")
            else:
                branches.append(_txt(k))
        branches = [b for b in branches if b]
        if not root and not branches:
            return None
        return {"root": root or "الدرس", "branches": branches[:6]}
    if isinstance(mm, list):
        branches = []
        for k in mm:
            if isinstance(k, dict):
                branches.append(_txt(_pick(k, "title", "name", "label", "text")))
            else:
                branches.append(_txt(k))
        branches = [b for b in branches if b]
        if not branches:
            return None
        return {"root": "الدرس", "branches": branches[:6]}
    root = _txt(mm)
    return {"root": root, "branches": []} if root else None


# ---------------------------------------------------------------- scenes ----
def build_scenes(lesson: dict, *, max_sections: int = MAX_SECTIONS) -> list[dict]:
    """Scene list; each scene has kind, on-screen fields and `narration`."""
    scenes: list[dict] = []
    title = lesson["title"]
    summary = lesson["summary"][:SUMMARY_ITEMS]

    intro_body = _first_sentences(summary[0], 120) if summary else "شرح مبسط وسريع."
    scenes.append({
        "kind": "title", "title": title, "body": intro_body,
        "narration": f"أهلاً بيك. الدرس النهاردة عن {title}. " +
                     (_sentence(_first_sentences(summary[0], 140)) if summary else ""),
    })

    rest = summary[1:] if summary else []
    for gi, group in enumerate(_chunks(rest[:4], 2)):
        lead = "خلينا نمسك أهم النقاط في الدرس بسرعة. " if gi == 0 else "وكمان نقطة مهمة. "
        scenes.append({
            "kind": "bullets", "title": "أهم النقاط", "items": group,
            "narration": lead + " ".join(_sentence(_first_sentences(x, 120)) for x in group),
        })

    for sec in lesson["sections"][:max_sections]:
        body = _first_sentences(sec["body"], BODY_CHARS)
        narr = ""
        if sec["heading"]:
            narr += _sentence(sec["heading"]) + " "
        if body:
            narr += _sentence(body)
        scenes.append({
            "kind": "text", "title": sec["heading"], "body": body,
            "narration": narr or _sentence(sec["heading"]),
        })

    terms = lesson["terms"][:TERM_ITEMS]
    for gi, group in enumerate(_chunks(terms, 3)):
        lead = "خلينا نثبّت أهم المصطلحات. " if gi == 0 else "وكمان مصطلحات تانية. "
        spoken = " ".join(f"{t}: {_first_sentences(m, 80)}." for t, m in group if m)
        if not spoken.strip():
            spoken = "، ".join(t for t, _ in group)
        scenes.append({
            "kind": "terms", "title": "مصطلحات مهمة", "items": group,
            "narration": lead + spoken,
        })

    for qa in lesson["quiz"][:QUIZ_ITEMS]:
        opts = qa["options"][:4]
        scenes.append({
            "kind": "quiz_q", "title": qa["question"], "options": opts,
            "narration": "سؤال سريع قبل ما نقفل. " + _sentence(qa["question"]) +
                         (" " + "، ولا ".join(_strip_enum(o) for o in opts[:3]) + "؟" if opts else "") +
                         " خد ثانية وفكر.",
        })
        answer = qa["answer"] or (opts[0] if opts else "")
        if answer:
            scenes.append({
                "kind": "quiz_a", "title": qa["question"], "answer": answer,
                "options": opts, "body": answer,
                "narration": "الإجابة: " + _sentence(answer),
            })

    mm = lesson["mindmap"]
    if mm and (mm.get("branches") or mm.get("root")):
        scenes.append({
            "kind": "mindmap", "title": "الخريطة الذهنية", "root": mm["root"],
            "items": mm["branches"],
            "narration": ("الخريطة الذهنية دي بتجمع الدرس كله في نظرة واحدة: " +
                          "، ".join(mm["branches"][:6]) + ".") if mm["branches"]
                         else "الخريطة الذهنية دي بتجمع الدرس كله في نظرة واحدة.",
        })

    scenes.append({
        "kind": "outro", "title": "خلصنا " + title, "body": "راجع الدرس بعد شوية، وبالتوفيق.",
        "narration": f"كده خلصنا {title}. راجع الدرس تاني بعد شوية، وبالتوفيق.",
    })
    return scenes
