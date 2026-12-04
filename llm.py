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

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
POLL_URL = "https://text.pollinations.ai/openai"
POLL_MODEL = os.getenv("POLL_MODEL", "openai")

MAX_SOURCE_CHARS = int(os.getenv("MAX_SOURCE_CHARS", "16000"))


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


def _gemini_text(prompt: str, image: bytes | None = None, mime: str = "image/jpeg") -> str:
    parts = [{"text": prompt}]
    if image:
        parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(image).decode()}})
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent?key={GEMINI_KEY}"
    )
    out = _post_json(
        url,
        {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0.35, "maxOutputTokens": 8192},
        },
    )
    cands = out.get("candidates") or []
    if not cands:
        raise RuntimeError("gemini: empty response")
    chunks = cands[0].get("content", {}).get("parts", [])
    return "".join(c.get("text", "") for c in chunks)


_poll_lock = threading.Lock()
_poll_last = [0.0]


def _poll_text(prompt: str) -> str:
    """Keyless fallback. The free tier allows ~1 reply / 45s per IP, so calls are serialized and paced."""
    with _poll_lock:
        last = None
        for _ in range(4):
            wait = 46 - (time.time() - _poll_last[0])
            if wait > 0:
                time.sleep(wait)
            payload = json.dumps(
                {
                    "model": POLL_MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.35,
                    "max_tokens": 6000,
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
                if e.code != 402:
                    time.sleep(3)
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(3)
        raise last or RuntimeError("pollinations failed")


def _generate(prompt: str, image: bytes | None = None, mime: str = "image/jpeg") -> str:
    if GEMINI_KEY:
        try:
            return _gemini_text(prompt, image=image, mime=mime)
        except Exception:  # noqa: BLE001
            if image is not None:
                raise
    return _poll_text(prompt)


def ocr_image(image: bytes, mime: str = "image/jpeg") -> str:
    """Transcribe a photo of a lesson page into clean Arabic text (vision)."""
    if not GEMINI_KEY:
        raise RuntimeError("no vision provider configured")
    prompt = (
        "انقل كل النص المكتوب في الصورة كما هو بالعربية، سطر بسطر، من غير أي تعليق أو شرح. "
        "لو فيه عناوين أو نقاط أو معادلات انقلها بنفس الترتيب. لو فيه جزء مش واضح اكتب [غير واضح]."
    )
    return _gemini_text(prompt, image=image, mime=mime).strip()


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


def analyze(lesson_text: str, progress=None) -> dict:
    text = lesson_text.strip()
    truncated = False
    if len(text) > MAX_SOURCE_CHARS:
        text = text[:MAX_SOURCE_CHARS]
        truncated = True
    a = _parse(_generate(PROMPT_A + text))
    if progress:
        progress(1)
    b = {}
    try:
        b = _parse(_generate(PROMPT_B + text))
    except Exception:  # noqa: BLE001
        b = {}
    merged = {**a, "quiz": b.get("quiz", []), "mindmap": b.get("mindmap", {})}
    data = _norm(merged)
    data["truncated"] = truncated
    return data


def ask(lesson_text: str, question: str) -> str:
    prompt = (
        "أنت مساعد مذاكرة. جاوب سؤال الطالب من نص الدرس اللي تحت بس، "
        "بلغة عربية بسيطة ومباشرة، في ٣-٦ أسطر. لو الإجابة مش في النص قول كده بوضوح "
        "وبعدين ادّي إجابة عامة قصيرة.\n\n"
        f"نص الدرس:\n{lesson_text[:MAX_SOURCE_CHARS]}\n\nالسؤال: {question}\n\nالإجابة:"
    )
    return _generate(prompt).strip()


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
