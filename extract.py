"""Turn an uploaded lesson (PDF or image) into plain text."""
import re

import fitz  # pymupdf

import llm

MAX_BYTES = 20 * 1024 * 1024


def clean(t: str) -> str:
    t = t.replace("\u200f", "").replace("\u200e", "")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def pdf_text(data: bytes) -> str:
    doc = fitz.open(stream=data, filetype="pdf")
    pages = [p.get_text("text") for p in doc]
    return clean("\n\n".join(pages))


def pdf_page_png(data: bytes, max_pages: int = 6) -> list[bytes]:
    """Rasterize the first pages of a scanned PDF so vision can read them."""
    doc = fitz.open(stream=data, filetype="pdf")
    out = []
    for page in list(doc)[:max_pages]:
        pix = page.get_pixmap(dpi=150)
        out.append(pix.tobytes("png"))
    return out


def from_file(data: bytes, filename: str, content_type: str) -> str:
    if len(data) > MAX_BYTES:
        raise ValueError("large")
    name = (filename or "").lower()
    ctype = (content_type or "").lower()
    is_pdf = name.endswith(".pdf") or "pdf" in ctype

    if is_pdf:
        text = pdf_text(data)
        if len(text) >= 200:
            return text
        if not llm.has_vision():
            raise RuntimeError("scanned_pdf")
        pages = pdf_page_png(data)
        chunks = [llm.ocr_image(p, "image/png") for p in pages]
        text = clean("\n\n".join(chunks))
        if len(text) < 50:
            raise RuntimeError("no_text")
        return text

    if ctype.startswith("image/") or re.search(r"\.(png|jpe?g|webp|heic|bmp)$", name):
        if not llm.has_vision():
            raise RuntimeError("need_client_ocr")
        text = clean(llm.ocr_image(data, ctype or "image/jpeg"))
        if len(text) < 30:
            raise RuntimeError("no_text")
        return text

    raise RuntimeError("unsupported")
