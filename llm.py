"""LLM providers for the study app.

Primary: Google Gemini (free tier) when GEMINI_API_KEY is set.
Fallback: Pollinations text API (keyless, free).

Kept provider-agnostic so later phases can add more models.
"""
import base64
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
POLL_URL = "https://text.pollinations.ai/openai"
POLL_MODEL = os.getenv("POLL_MODEL", "openai")

MAX_SOURCE_CHARS = int(os.getenv("MAX_SOURCE_CHARS", "16000"))

# 2.5-flash thinks before answering by default, which is most of the wait.
# These tasks are extraction, not reasoning, so the budget is 0.
THINKING_BUDGET = int(os.getenv("GEMINI_THINKING_BUDGET", "0"))
ASK_CHARS = int(os.getenv("MUZAKIR_ASK_CHARS", "5000"))
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="llm")


def provider_name() -> str:
    return "gemini" if GEMINI_KEY else "pollinations"


def has_vision() -> bool:
    return bool(GEMINI_KEY)


def _post_json(url, payload, headers=None, timeout=150, tries=3):
    data = json.dumps(payload).encode("utf-8")
    h = {"Content-Type": "application/json"}
    if headers:
        h.update(headers)
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers=h, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:400]
            last = RuntimeError(f"HTTP {e.code}: {body}")
            if e.code in (400, 401, 403, 404):
                raise last
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(2 + attempt * 3)
    raise last if last else RuntimeError("request failed")


def _gemini_text(prompt: str, image: bytes | None = None, mime: str = "image/jpeg",
                 max_tokens: int = 8192) -> str:
    parts = [{"text": prompt}]
    if image:
        parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(image).decode()}})
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent?key={GEMINI_KEY}"
    )
    cfg = {"temperature": 0.35, "maxOutputTokens": max_tokens}
    if THINKING_BUDGET >= 0:
        cfg["thinkingConfig"] = {"thinkingBudget": THINKING_BUDGET}
    body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": cfg}
    try:
        out = _post_json(url, body)
    except Exception as e:
        if "thinking" not in str(e).lower():
            raise
        cfg.pop("thinkingConfig", None)
        out = _post_json(url, body)
    cands = out.get("candidates") or []
    if not cands:
        raise RuntimeError("gemini: empty response")
    chunks = cands[0].get("content", {}).get("parts", [])
    return "".join(c.get("text", "") for c in chunks)


_poll_lock = threading.Lock()
_poll_last = [0.0]


_poll_lock = threading.Lock()
_poll_last = [0.0]
# Free tier throttles per IP. Wait only when the provider says no, instead of
# parking every call for a fixed 46s up front.
POLL_MIN_INTERVAL = float(os.getenv("POLL_MIN_INTERVAL", "0"))
_POLL_SEM = threading.Semaphore(max(1, int(os.getenv("POLL_CONCURRENCY", "2"))))


def _poll_text(prompt: str, max_tokens: int = 6000) -> str:
    with _POLL_SEM:
        last = None
        for attempt in range(4):
            gap = time.time() - _poll_last[0]
            if POLL_MIN_INTERVAL > 0 and gap < POLL_MIN_INTERVAL:
                time.sleep(POLL_MIN_INTERVAL - gap)
            payload = json.dumps(
                {
                    "model": POLL_MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.35,
                    "max_tokens": max_tokens,
                }
            ).encode()
            req = urllib.request.Request(POLL_URL, data=payload, headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=150) as r:
                    out = json.loads(r.read().decode("utf-8", "replace"))
                _poll_last[0] = time.time()
                return out["choices"][0]["message"]["content"]
            except urllib.error.HTTPError as e:
                _poll_last[0] = time.time()
                last = RuntimeError(f"HTTP {e.code}")
                if e.code in (402, 429):
                    time.sleep(min(20, 4 * (2 ** attempt)))
                elif e.code >= 500:
                    time.sleep(2 + attempt * 2)
                else:
                    raise last
            except Exception as e:
                last = e
                time.sleep(2)
        raise last or RuntimeError("pollinations failed")


def _generate(prompt: str, image: bytes | None = None, mime: str = "image/jpeg",
              max_tokens: int = 8192) -> str:
    if GEMINI_KEY:
        try:
            return _gemini_text(prompt, image=image, mime=mime, max_tokens=max_tokens)
        except Exception:
            if image is not None:
                raise
    return _poll_text(prompt, max_tokens=max_tokens)


def ocr_image(image: bytes, mime: str = "image/jpeg") -> str:
    """Transcribe a photo of a lesson page into clean Arabic text (vision)."""
    if not GEMINI_KEY:
        raise RuntimeError("no vision provider configured")
    prompt = (
        "انقل كل النص المكتوب في الصورة كما هو بالعربية، سطر بسطر، من غير أي تعليق أو شرح. "
        "الصورة غالباً مصورة بالموبايل، فممكن تكون مايلة أو الإضاءة فيها وحشة أو فيها ظل: "
        "اقرا الكلام صحّ مهما كان الميل، ومتخمّنش كلمة مش واضحة — اكتب مكانها [غير واضح]. "
        "لو فيه عناوين أو نقاط أو جداول أو معادلات انقلها بنفس الترتيب. "
        "المصطلحات العلمية الإنجليزية سيبها إنجليزي زي ما هي."
    )
    return _gemini_text(prompt, image=image, mime=mime, max_tokens=4096).strip()


RULES = """أنت مساعد مذاكرة مصري بسيط وواضح، بتساعد طالب في كلية الصيدلة.
قواعد:
- بالعربي المصري المبسط، والمصطلحات العلمية سيبها بالإنجليزي بين قوسين لو لازم.
- خليك أمين مع النص: متألفش معلومات مش موجودة فيه.
- رجّع JSON صحيح ١٠٠٪ بس، من غير أي كلام برّه الـ JSON ومن غير ```.
"""

PROMPT_A = RULES + """
حوّل نص الدرس تحت لـ JSON بالمفاتيح دي بالظبط:
{
  "title": "عنوان قصير (٤-٨ كلمات)",
  "summary": ["٦ إلى ٨ نقاط قصيرة، كل نقطة سطر واحد"],
  "explanation": [{"heading": "عنوان جزء", "body": "شرح مبسط ٣-٥ أسطر"}],
  "key_terms": [{"term": "المصطلح", "meaning": "معناه في سطر"}]
}
الشرح ٤ إلى ٥ أجزاء بس، والمصطلحات ٥ إلى ٨.

نص الدرس:
"""

PROMPT_B = RULES + """
من نص الدرس تحت اعمل JSON بالمفاتيح دي بالظبط:
{
  "quiz": [{"question": "سؤال", "options": ["أ", "ب", "ج", "د"], "correct_index": 0, "explanation": "ليه دي الإجابة الصح في سطر"}],
  "mindmap": {"title": "عنوان الدرس", "children": [{"title": "فرع", "children": [{"title": "تفصيلة"}]}]}
}
٦ أسئلة اختيار من متعدد (٤ اختيارات، correct_index رقم من ٠ لـ ٣ وياريت تنوّع مكانه)، وخريطة ذهنية فيها ٤ إلى ٦ فروع، كل فرع ٢ إلى ٤ تفاصيل قصيرة.

نص الدرس:
"""


PROMPT_AB = RULES + """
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


def _repair_json(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```(?:json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    i, j = text.find("{"), text.rfind("}")
    if i >= 0 and j > i:
        text = text[i : j + 1]
    text = re.sub(r",\s*([}\]])", r"\1", text)
    return text


def _parse(text: str) -> dict:
    try:
        return json.loads(_repair_json(text))
    except Exception:  # noqa: BLE001
        # one retry asking for valid JSON only
        fixed = _generate(
            "رجّع نفس المحتوى ده كـ JSON صحيح بس، من غير أي كلام إضافي:\n\n" + text[:12000]
        )
        return json.loads(_repair_json(fixed))


def _norm(data: dict) -> dict:
    def s(v, default=""):
        return v.strip() if isinstance(v, str) else default

    out = {"title": s(data.get("title")) or "درس من غير عنوان"}
    out["summary"] = [s(x) for x in (data.get("summary") or []) if s(x)][:10]

    expl = []
    for item in data.get("explanation") or []:
        if isinstance(item, dict) and (s(item.get("body")) or s(item.get("heading"))):
            expl.append({"heading": s(item.get("heading")) or "شرح", "body": s(item.get("body"))})
        elif isinstance(item, str) and item.strip():
            expl.append({"heading": "شرح", "body": item.strip()})
    out["explanation"] = expl

    terms = []
    for t in data.get("key_terms") or []:
        if isinstance(t, dict) and s(t.get("term")):
            terms.append({"term": s(t.get("term")), "meaning": s(t.get("meaning"))})
    out["key_terms"] = terms[:12]

    quiz = []
    for q in data.get("quiz") or []:
        if not isinstance(q, dict):
            continue
        opts = [s(o) for o in (q.get("options") or []) if s(o)]
        if not s(q.get("question")) or len(opts) < 2:
            continue
        try:
            ci = int(q.get("correct_index", 0))
        except Exception:  # noqa: BLE001
            ci = 0
        if not 0 <= ci < len(opts):
            ci = 0
        quiz.append(
            {
                "question": s(q.get("question")),
                "options": opts[:4],
                "correct_index": ci,
                "explanation": s(q.get("explanation")),
            }
        )
    out["quiz"] = quiz[:10]

    mm = data.get("mindmap") or {}

    def branch(node, depth=0):
        if not isinstance(node, dict):
            return None
        title = s(node.get("title"))
        if not title:
            return None
        kids = []
        if depth < 3:
            for k in node.get("children") or []:
                b = branch(k, depth + 1)
                if b:
                    kids.append(b)
        return {"title": title[:80], "children": kids[:7]}

    root = branch(mm) or {"title": out["title"], "children": []}
    out["mindmap"] = root
    return out


_CACHE: dict = {}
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


def _split_analyze(text: str) -> dict:
    fa = _POOL.submit(_gen_json, PROMPT_A + text)
    fb = _POOL.submit(_gen_json, PROMPT_B + text)
    a = fa.result()
    try:
        b = fb.result()
    except Exception:
        b = {}
    return {**a, "quiz": b.get("quiz", []), "mindmap": b.get("mindmap", {})}


def analyze(lesson_text: str, progress=None) -> dict:
    text = lesson_text.strip()
    truncated = False
    if len(text) > MAX_SOURCE_CHARS:
        text = text[:MAX_SOURCE_CHARS]
        truncated = True
    key = ("a", hash(text))
    cached = _cache_get(key)
    if cached is not None:
        return dict(cached)
    # One request instead of two: on a throttled free tier that is the whole
    # difference between ~45s and ~90s.
    try:
        data = _norm(_gen_json(PROMPT_AB + text, 6000))
        if not data.get("summary") and not data.get("explanation"):
            raise RuntimeError("empty")
    except Exception:
        data = _norm(_split_analyze(text))
    if progress:
        progress(1)
    data["truncated"] = truncated
    _cache_put(key, data)
    return dict(data)


def _gen_json(prompt: str, max_tokens: int = 4200) -> dict:
    return _parse(_generate(prompt, max_tokens=max_tokens))


_WORD = re.compile(r"[^\w\u0600-\u06FF]+")
_STOP = {"في", "من", "على", "عن", "الى", "إلى", "اللي", "التي", "الذي", "هو", "هي", "ما", "ماذا",
         "ايه", "إيه", "كيف", "ازاي", "إزاي", "ليه", "لماذا", "هل", "و", "او", "أو", "then", "the",
         "and", "of", "is", "what", "how", "why", "a", "an", "to", "in"}


def _words(s: str) -> list:
    s = re.sub(r"[\u064B-\u0652\u0670]", "", str(s or "").lower())
    s = re.sub(r"[\u060C\u061B\u061F\u066B\u066C\u06D4]", " ", s)
    return [w for w in _WORD.split(s) if len(w) > 2 and w not in _STOP]


def _excerpt(text: str, question: str, budget: int = ASK_CHARS) -> str:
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


def ask(lesson_text: str, question: str) -> str:
    key = ("q", hash(lesson_text), question.strip()[:200])
    cached = _cache_get(key)
    if cached is not None:
        return cached
    excerpt = _excerpt(lesson_text, question)
    prompt = (
        "أنت مساعد مذاكرة. جاوب سؤال الطالب من نص الدرس اللي تحت بس، "
        "بلغة عربية بسيطة ومباشرة، في ٣-٦ أسطر. لو الإجابة مش في النص قول كده بوضوح "
        "وبعدين ادّي إجابة عامة قصيرة.\n\n"
        f"نص الدرس:\n{excerpt}\n\nالسؤال: {question}\n\nالإجابة:"
    )
    answer = _generate(prompt, max_tokens=900).strip()
    _cache_put(key, answer)
    return answer


def audio_script(lesson: dict) -> str:
    parts = [f"ملخص درس {lesson.get('title','')}."]
    if lesson.get("summary"):
        parts.append("أهم النقاط:")
        for i, p in enumerate(lesson["summary"][:7], 1):
            parts.append(f"{i}. {p}")
    if lesson.get("key_terms"):
        parts.append("ومصطلحات مهمة:")
        for t in lesson["key_terms"][:5]:
            parts.append(f"{t['term']}: {t['meaning']}")
    parts.append("كده تكون خدت فكرة سريعة عن الدرس. ذاكر تاني وبالتوفيق.")
    return " ".join(parts)[:1800]
