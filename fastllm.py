"""Speed layer: patches llm/ocr at import so the app answers faster.

What it changes:
- analyze(): one request instead of two (the free tier is throttled per IP)
- pollinations: no fixed 46s parking before every call; back off only when the
  provider actually rejects (402/429), two calls may run at once
- ask(): send only the paragraphs that match the question, and cache repeats
- ocr.image_to_text(): straighten, enlarge and boost contrast before Tesseract

Imported once from app.py; everything else keeps calling llm/ocr as before.
"""
from __future__ import annotations

import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import llm
import ocr

_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="fast")
_POLL_SEM = threading.Semaphore(max(1, int(os.getenv("POLL_CONCURRENCY", "2"))))
_POLL_LAST = [0.0]
ASK_CHARS = int(os.getenv("MUZAKIR_ASK_CHARS", "5000"))
THINKING_BUDGET = int(os.getenv("GEMINI_THINKING_BUDGET", "0"))

PROMPT_AB = llm.RULES + """
حوّل نص الدرس تحت لـ JSON واحد بالمفاتيح دي بالظبط، ومفيش أي كلام برّه الـ JSON:
{
  "title": "عنوان قصير (٤-٨ كلمات)",
  "summary": ["٦ إلى ٨ نقاط قصيرة، كل نقطة سطر واحد"],
  "explanation": [{"heading": "عنوان جزء", "body": "شرح مبسط ٣-٥ أسطر"}],
  "key_terms": [{"term": "المصطلح", "meaning": "معناه في سطر"}],
  "quiz": [{"question": "سؤال", "options": ["أ", "ب", "ج", "د"], "correct_index": 0, "explanation": "ليه دي الإجابة الصح في سطر"}],
  "mindmap": {"title": "عنوان الدرس", "children": [{"title": "فرع", "children": [{"title": "تفصيلة"}]}]}
}
الشرح ٤ إلى ٥ أجزاء، المصطلحات ٥ إلى ٨، الأسئلة ٦ (٤ اختيارات، correct_index من ٠ لـ ٣)،
وخريطة ذهنية فيها ٤ إلى ٦ فروع كل فرع ٢ إلى ٤ تفاصيل قصيرة.

نص الدرس:
"""


def _gemini_text(prompt, image=None, mime="image/jpeg", max_tokens=8192):
    parts = [{"text": prompt}]
    if image:
        import base64
        parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(image).decode()}})
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{llm.GEMINI_MODEL}:generateContent?key={llm.GEMINI_KEY}"
    )
    cfg = {"temperature": 0.35, "maxOutputTokens": max_tokens}
    if THINKING_BUDGET >= 0:
        cfg["thinkingConfig"] = {"thinkingBudget": THINKING_BUDGET}
    body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": cfg}
    try:
        out = llm._post_json(url, body)
    except Exception as exc:  # noqa: BLE001 - older models reject thinkingConfig
        if "thinking" not in str(exc).lower():
            raise
        cfg.pop("thinkingConfig", None)
        out = llm._post_json(url, body)
    cands = out.get("candidates") or []
    if not cands:
        raise RuntimeError("gemini: empty response")
    return "".join(c.get("text", "") for c in cands[0].get("content", {}).get("parts", []))


def _poll_text(prompt, max_tokens=6000):
    with _POLL_SEM:
        last = None
        for attempt in range(4):
            payload = json.dumps({
                "model": llm.POLL_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.35,
                "max_tokens": max_tokens,
            }).encode()
            req = urllib.request.Request(llm.POLL_URL, data=payload,
                                         headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=150) as r:
                    out = json.loads(r.read().decode("utf-8", "replace"))
                _POLL_LAST[0] = time.time()
                return out["choices"][0]["message"]["content"]
            except urllib.error.HTTPError as exc:
                _POLL_LAST[0] = time.time()
                last = RuntimeError(f"HTTP {exc.code}")
                if exc.code in (402, 429):
                    time.sleep(min(20, 4 * (2 ** attempt)))
                elif exc.code >= 500:
                    time.sleep(2 + attempt * 2)
                else:
                    raise last
            except Exception as exc:  # noqa: BLE001
                last = exc
                time.sleep(2)
        raise last or RuntimeError("pollinations failed")


def _generate(prompt, image=None, mime="image/jpeg", max_tokens=8192):
    if llm.GEMINI_KEY:
        try:
            return _gemini_text(prompt, image=image, mime=mime, max_tokens=max_tokens)
        except Exception:  # noqa: BLE001
            if image is not None:
                raise
    return _poll_text(prompt, max_tokens=max_tokens)


_CACHE = {}
_CACHE_MAX = 60


def _cache_get(key):
    item = _CACHE.get(key)
    if not item:
        return None
    if time.time() - item[0] > 3 * 3600:
        _CACHE.pop(key, None)
        return None
    return item[1]


def _cache_put(key, value):
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)), None)
    _CACHE[key] = (time.time(), value)


def _gen_json(prompt, max_tokens=4200):
    return llm._parse(_generate(prompt, max_tokens=max_tokens))


def _split_analyze(text):
    fa = _POOL.submit(_gen_json, llm.PROMPT_A + text)
    fb = _POOL.submit(_gen_json, llm.PROMPT_B + text)
    a = fa.result()
    try:
        b = fb.result()
    except Exception:  # noqa: BLE001
        b = {}
    return {**a, "quiz": b.get("quiz", []), "mindmap": b.get("mindmap", {})}


def analyze(lesson_text, progress=None):
    text = (lesson_text or "").strip()
    truncated = False
    if len(text) > llm.MAX_SOURCE_CHARS:
        text = text[: llm.MAX_SOURCE_CHARS]
        truncated = True
    key = ("a", hash(text))
    cached = _cache_get(key)
    if cached is not None:
        return dict(cached)
    try:
        data = llm._norm(_gen_json(PROMPT_AB + text, 6000))
        if not data.get("summary") and not data.get("explanation"):
            raise RuntimeError("empty")
    except Exception:  # noqa: BLE001
        data = llm._norm(_split_analyze(text))
    if progress:
        progress(1)
    data["truncated"] = truncated
    _cache_put(key, data)
    return dict(data)


_WORD = re.compile(r"[^\w\u0600-\u06FF]+")
_STOP = {"في", "من", "على", "عن", "الى", "إلى", "اللي", "التي", "الذي", "هو", "هي", "ما",
         "ماذا", "ايه", "إيه", "كيف", "ازاي", "إزاي", "ليه", "لماذا", "هل", "و", "او", "أو",
         "then", "the", "and", "of", "is", "what", "how", "why", "a", "an", "to", "in"}


def _words(s):
    s = re.sub(r"[\u064B-\u0652\u0670]", "", str(s or "").lower())
    s = re.sub(r"[\u060C\u061B\u061F\u066B\u066C\u06D4]", " ", s)
    return [w for w in _WORD.split(s) if len(w) > 2 and w not in _STOP]


def _excerpt(text, question, budget=ASK_CHARS):
    if len(text) <= budget:
        return text
    paras = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    if not paras:
        return text[:budget]
    qw = set(_words(question))
    scored = []
    for i, p in enumerate(paras):
        pw = _words(p)
        hits = sum(1 for w in pw if w in qw)
        scored.append((hits / (len(pw) ** 0.5 + 1), i, p))
    scored.sort(key=lambda x: (-x[0], x[1]))
    keep, total = [], 0
    for _, i, p in scored:
        if total + len(p) + 2 > budget:
            continue
        keep.append((i, p))
        total += len(p) + 2
        if total >= budget * 0.92:
            break
    keep.sort(key=lambda x: x[0])
    return "\n\n".join(p for _, p in keep) or text[:budget]


def ask(lesson_text, question):
    key = ("q", hash(lesson_text), (question or "").strip()[:200])
    cached = _cache_get(key)
    if cached is not None:
        return cached
    prompt = (
        "أنت مساعد مذاكرة. جاوب سؤال الطالب من نص الدرس اللي تحت بس، "
        "بلغة عربية بسيطة ومباشرة، في ٣-٦ أسطر. لو الإجابة مش في النص قول كده بوضوح "
        "وبعدين ادّي إجابة عامة قصيرة.\n\n"
        f"نص الدرس:\n{_excerpt(lesson_text, question)}\n\nالسؤال: {question}\n\nالإجابة:"
    )
    answer = _generate(prompt, max_tokens=900).strip()
    _cache_put(key, answer)
    return answer


def image_to_text(data, dpi=None):
    """Tesseract with the photo straightened and boosted first."""
    try:
        from PIL import Image, ImageFilter, ImageOps
    except Exception:  # noqa: BLE001
        return _orig_image_to_text(data)
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        img = ImageOps.exif_transpose(img)
        gray = img.convert("L")
        small = gray.copy()
        small.thumbnail((700, 700), Image.BILINEAR)
        best_angle, best_score = 0, -1.0
        for angle in range(-8, 9):
            rot = small.rotate(angle, resample=Image.BILINEAR, fillcolor=255)
            rows = list(rot.resize((1, rot.height), Image.BOX).getdata())
            mean = sum(rows) / max(1, len(rows))
            score = sum((v - mean) ** 2 for v in rows) / max(1, len(rows))
            if score > best_score:
                best_score, best_angle = score, angle
        if best_angle:
            gray = gray.rotate(best_angle, resample=Image.BILINEAR, expand=True, fillcolor=255)
        if gray.width < 1600:
            f = 1600 / gray.width
            gray = gray.resize((int(gray.width * f), int(gray.height * f)), Image.LANCZOS)
        gray = ImageOps.autocontrast(gray, cutoff=1)
        gray = gray.filter(ImageFilter.UnsharpMask(radius=1.4, percent=120, threshold=3))
        buf = io.BytesIO()
        gray.save(buf, "PNG")
        return _orig_image_to_text(buf.getvalue())
    except Exception:  # noqa: BLE001
        return _orig_image_to_text(data)


_orig_image_to_text = ocr.image_to_text

llm._gemini_text = _gemini_text
llm._poll_text = _poll_text
llm._generate = _generate
llm.analyze = analyze
llm.ask = ask
ocr.image_to_text = image_to_text
