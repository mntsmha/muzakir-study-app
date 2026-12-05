"""مُذاكِر — OCR for scanned lessons.

Most lecture handouts arrive as scanned PDFs (photos of pages, no text layer).
This module rasterizes each page and reads it with Tesseract (Arabic + English),
so the rest of the app gets plain text exactly like a digital PDF.

    import ocr
    text, meta = ocr.pdf_to_text(data, progress=cb)

Tesseract is a system package (tesseract-ocr + tesseract-ocr-ara). When it is
missing the caller falls back to whatever it did before.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import fitz  # pymupdf

DPI = int(os.environ.get("MUZAKIR_OCR_DPI", "250"))
MAX_PAGES = int(os.environ.get("MUZAKIR_OCR_MAX_PAGES", "10"))
LANGS = os.environ.get("MUZAKIR_OCR_LANGS", "ara+eng")
PAGE_TIMEOUT = int(os.environ.get("MUZAKIR_OCR_PAGE_TIMEOUT", "90"))


def have_ocr() -> bool:
    return bool(shutil.which("tesseract"))


def langs() -> set[str]:
    try:
        out = subprocess.run(["tesseract", "--list-langs"], capture_output=True,
                             text=True, timeout=20)
        return {ln.strip() for ln in (out.stdout or "").splitlines()[1:] if ln.strip()}
    except Exception:  # noqa: BLE001
        return set()


def _lang_arg() -> str:
    """Only ask for languages that are actually installed."""
    have = langs()
    want = [x for x in LANGS.split("+") if x]
    keep = [x for x in want if x in have]
    return "+".join(keep) or ("eng" if "eng" in have else "")


_AR_FIX = [
    (re.compile(r"[\u064B-\u0652\u0670]"), ""),      # stray harakat
    (re.compile(r"[ \t]{2,}"), " "),
    (re.compile(r"[\u200b\u200e\u200f\ufeff]"), ""),
    (re.compile(r"\n{3,}"), "\n\n"),
]


def tidy(text: str) -> str:
    t = str(text or "")
    for rx, rep in _AR_FIX:
        t = rx.sub(rep, t)
    # tesseract likes to split words with a lone pipe / underscore
    t = re.sub(r"(?<=[^\s])[|_](?=[^\s])", " ", t)
    return t.strip()


def _ocr_png(path: Path, lang: str, psm: int) -> str:
    args = ["tesseract", str(path), "stdout", "-l", lang, "--psm", str(psm)]
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=PAGE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return ""
    if out.returncode != 0:
        return ""
    return out.stdout or ""


def page_png(page, dpi: int = DPI) -> bytes:
    pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
    return pix.tobytes("png")


def image_to_text(data: bytes, dpi: int = DPI) -> str:
    """OCR one image (a photo or a single page scan)."""
    lang = _lang_arg()
    if not lang:
        return ""
    with tempfile.TemporaryDirectory(prefix="muzakir-ocr-") as td:
        p = Path(td) / "page.png"
        p.write_bytes(data)
        text = _ocr_png(p, lang, 3)
        if len(tidy(text)) < 25:
            alt = _ocr_png(p, lang, 6)
            if len(tidy(alt)) > len(tidy(text)):
                text = alt
        return tidy(text)


def pdf_to_text(data: bytes, max_pages: int = MAX_PAGES, dpi: int = DPI,
                progress=None) -> tuple[str, dict]:
    """Rasterize + OCR the pages of a scanned PDF.

    Returns (text, meta) where meta has pages, pages_done, seconds, dpi, langs.
    """
    t0 = time.time()
    lang = _lang_arg()
    if not lang:
        return "", {"error": "no tesseract languages installed", "seconds": 0}

    doc = fitz.open(stream=data, filetype="pdf")
    total = len(doc)
    use = min(total, max(1, max_pages))
    chunks: list[str] = []
    with tempfile.TemporaryDirectory(prefix="muzakir-ocr-") as td:
        for i in range(use):
            page = doc[i]
            p = Path(td) / f"p{i:02d}.png"
            p.write_bytes(page_png(page, dpi))
            text = _ocr_png(p, lang, 3)
            if len(tidy(text)) < 25:          # dense multi-column pages
                alt = _ocr_png(p, lang, 6)
                if len(tidy(alt)) > len(tidy(text)):
                    text = alt
            chunks.append(tidy(text))
            if progress:
                try:
                    progress(i + 1, use)
                except Exception:  # noqa: BLE001
                    pass
    doc.close()
    text = "\n\n".join(c for c in chunks if c)
    meta = {
        "pages": total,
        "pages_ocr": use,
        "truncated": total > use,
        "dpi": dpi,
        "langs": lang,
        "seconds": round(time.time() - t0, 1),
    }
    return text, meta
