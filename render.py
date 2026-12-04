"""Frame rendering for مُذاكِر explainer videos.

Everything is drawn with Pillow at 2x supersampling (2560x1440) and downscaled by
ffmpeg, so Arabic text stays crisp. Arabic shaping/ordering is done by libraqm
(Pillow's `direction="rtl"`, `language="ar"`), not by manual reshaper hacks.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

# ---------------------------------------------------------------- canvas ----
W, H = 1280, 720          # logical / output size (16:9)
SS = 2                    # supersample factor for text layers
CW, CH = W * SS, H * SS

FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"

# Brand (matches the app: teal on light, but the video uses a dark stage so the
# graphics read on a phone screen in a dim room).
BG_TOP = (6, 24, 23)
BG_BOTTOM = (12, 40, 37)
TEAL = (20, 184, 166)
TEAL_SOFT = (94, 234, 212)
INK = (246, 245, 240)
MUTED = (167, 196, 191)
CARD = (11, 38, 35, 226)
CARD_BORDER = (20, 184, 166, 90)

_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    """weight: 'regular' | 'semibold' | 'bold'. size in logical px."""
    key = (weight, size)
    if key not in _FONT_CACHE:
        name = {"regular": "Cairo-Regular.ttf", "semibold": "Cairo-SemiBold.ttf",
                "bold": "Cairo-Bold.ttf"}[weight]
        _FONT_CACHE[key] = ImageFont.truetype(str(FONT_DIR / name), int(size * SS))
    return _FONT_CACHE[key]


# ------------------------------------------------------------------ text ----
_BAD_CHARS = re.compile(r"[*_#`>|]+")


def clean(text: str) -> str:
    """Strip light markdown so it does not get read out or drawn literally."""
    text = _BAD_CHARS.sub("", str(text or ""))
    text = re.sub(r"^\s*[-•●]\s*", "", text, flags=re.M)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def _measure(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont) -> float:
    if not text:
        return 0.0
    return draw.textlength(text, font=f, direction="rtl", language="ar")


def wrap(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont,
         max_w: float, max_lines: int = 0) -> list[str]:
    """Word-wrap Arabic text to a pixel width (logical units)."""
    lines: list[str] = []
    for para in str(text).split("\n"):
        para = clean(para)
        if not para:
            if lines:
                lines.append("")
            continue
        words = para.split(" ")
        cur = ""
        for wd in words:
            cand = (cur + " " + wd).strip()
            if _measure(draw, cand, f) <= max_w or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = wd
        if cur:
            lines.append(cur)
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        if lines:
            lines[-1] = lines[-1].rstrip(" .،") + "…"
    return lines


def line_height(f: ImageFont.FreeTypeFont) -> int:
    asc, desc = f.getmetrics()
    return int((asc + desc) * 1.14)


def draw_rtl(draw: ImageDraw.ImageDraw, xy: tuple[float, float], text: str,
             f: ImageFont.FreeTypeFont, fill, max_w: float,
             max_lines: int = 0, anchor: str = "ra") -> int:
    """Draw wrapped RTL text. xy is the (x, y) of the anchor point.

    Returns the y coordinate just below the last line.
    """
    x, y = xy
    lh = line_height(f)
    for ln in wrap(draw, text, f, max_w, max_lines):
        draw.text((x, y), ln, font=f, fill=fill, anchor=anchor,
                  direction="rtl", language="ar")
        y += lh
    return y


def text_h(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont,
           max_w: float, max_lines: int = 0) -> int:
    return len(wrap(draw, text, f, max_w, max_lines)) * line_height(f)


# ------------------------------------------------------------- primitives ----
def rounded(draw: ImageDraw.ImageDraw, box, radius: int, fill=None,
            outline=None, width: int = 2):
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


_BG_CACHE: dict[str, Image.Image] = {}


def background(kind: str = "default") -> Image.Image:
    """Dark stage with a soft teal glow (cached per variant: the blur is costly)."""
    if kind in _BG_CACHE:
        return _BG_CACHE[kind]
    base = Image.new("RGB", (CW, CH), BG_TOP)
    d = ImageDraw.Draw(base)
    for i in range(CH):
        t = i / CH
        d.line([(0, i), (CW, i)], fill=tuple(
            int(BG_TOP[c] + (BG_BOTTOM[c] - BG_TOP[c]) * t) for c in range(3)))

    glow = Image.new("RGB", (CW, CH), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    tint = {"title": (14, 116, 108), "quiz": (26, 92, 120), "outro": (14, 116, 108)}.get(kind, (10, 78, 72))
    gd.ellipse([-CW * 0.30, -CH * 0.55, CW * 0.55, CH * 0.55], fill=tint)
    glow = glow.filter(ImageFilter.GaussianBlur(CW * 0.14))
    base = Image.blend(base, Image.blend(base, glow, 0.55), 0.55)

    # faint dot grid for texture
    d = ImageDraw.Draw(base)
    step = 48 * SS
    for x in range(0, CW, step):
        for y in range(0, CH, step):
            d.ellipse([x, y, x + 2 * SS, y + 2 * SS], fill=(255, 255, 255, 7))
    _BG_CACHE[kind] = base
    return base


def overlay_layer(index: int, total: int) -> Image.Image:
    """Always-on chrome: small wordmark + progress bar (no fade-out)."""
    img = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    m = 64 * SS
    f = font("semibold", 22)
    d.text((m, m - 6 * SS), "مُذاكِر", font=f, fill=(255, 255, 255, 120),
           anchor="la", direction="rtl", language="ar")

    bar_w = CW - 2 * m
    y = CH - 54 * SS
    rounded(d, [m, y, m + bar_w, y + 6 * SS], radius=3 * SS, fill=(255, 255, 255, 38))
    frac = (index + 1) / max(total, 1)
    if frac > 0:
        rounded(d, [m, y, m + bar_w * frac, y + 6 * SS], radius=3 * SS, fill=(*TEAL, 210))
    return img


# ----------------------------------------------------------------- cards ----
MARGIN = 84          # logical px
BOTTOM = 108         # room for the progress bar


def _fit_list(d, items, weights, sizes, build, avail_h, gap):
    """Pick the largest font size / item count whose stack fits `avail_h`.

    build(font_size) -> list of item heights. Returns (size, count).
    """
    best = (sizes[-1], 1)
    for size in sizes:
        heights = build(size)
        for count in range(min(len(items), len(heights)), 0, -1):
            total = sum(heights[:count]) + gap * (count - 1)
            if total <= avail_h:
                return size, count
        best = (size, max(1, min(2, len(items))))
    return best


def _badge(d, right_x, y, label, fill, text_fill=INK):
    f = font("semibold", 23)
    w = d.textlength(label, font=f, direction="rtl", language="ar") + 46 * SS
    h = 48 * SS
    rounded(d, [right_x - w, y, right_x, y + h], radius=h / 2, fill=fill)
    d.text((right_x - 23 * SS, y + h / 2 + 1 * SS), label, font=f, fill=text_fill,
           anchor="rm", direction="rtl", language="ar")
    return y + h


def _centered(d, text, f, fill, max_w, max_lines, top, height, right_edge=None):
    """Draw a block vertically centered in [top, top+height]."""
    block = text_h(d, text, f, max_w, max_lines)
    y = top + max(0, (height - block) / 2)
    x = (CW / 2) if right_edge is None else right_edge
    anchor = "ma" if right_edge is None else "ra"
    return draw_rtl(d, (x, y), text, f, fill, max_w, max_lines, anchor=anchor)


def render_scene(scene: dict, index: int, total: int, out_dir: Path) -> dict:
    """Render the layers for one scene; returns paths to bg / text / overlay."""
    kind = scene.get("kind", "text")
    img = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    m = MARGIN * SS
    right = CW - m
    content_w = CW - 2 * m
    body_top = m + 96 * SS                     # below the heading
    avail_h = CH - BOTTOM * SS - body_top

    if kind in ("title", "outro"):
        f_title = font("bold", 64 if kind == "title" else 54)
        f_sub = font("regular", 30)
        title_lines = wrap(d, scene["title"], f_title, content_w, 3)
        sub_lines = wrap(d, scene.get("body", ""), f_sub, content_w, 3)
        block = len(title_lines) * line_height(f_title) + 34 * SS
        if sub_lines:
            block += len(sub_lines) * line_height(f_sub)
        y = (CH - block) / 2 - 10 * SS
        y = draw_rtl(d, (CW / 2, y), scene["title"], f_title, INK, content_w, 3, anchor="ma")
        d.rounded_rectangle([CW / 2 - 62 * SS, y + 12 * SS, CW / 2 + 62 * SS, y + 18 * SS],
                            radius=3 * SS, fill=TEAL)
        y += 44 * SS
        if sub_lines:
            draw_rtl(d, (CW / 2, y), scene.get("body", ""), f_sub, MUTED, content_w, 3, anchor="ma")

    elif kind == "bullets":
        f_head = font("bold", 42)
        y = draw_rtl(d, (right, m), scene["title"], f_head, INK, content_w, 1)
        items = scene.get("items", [])
        pad = 20 * SS
        gap = 16

        def heights(size):
            f = font("regular", size)
            return [max(text_h(d, it, f, content_w - 96 * SS, 2) + 2 * pad, 74 * SS) / SS
                    for it in items]

        size, count = _fit_list(d, items, None, [34, 32, 30, 28, 26], heights,
                                avail_h / SS, gap)
        f_item = font("regular", size)
        hs = [max(text_h(d, it, f_item, content_w - 96 * SS, 2) + 2 * pad, 74 * SS)
              for it in items[:count]]
        block = sum(hs) + gap * SS * (count - 1)
        y = body_top + max(0, (avail_h - block) / 2)
        for it, h in zip(items[:count], hs):
            rounded(d, [m, y, right, y + h], radius=18 * SS, fill=CARD,
                    outline=CARD_BORDER, width=2 * SS)
            cy = y + h / 2
            d.ellipse([right - 42 * SS, cy - 7 * SS, right - 28 * SS, cy + 7 * SS], fill=TEAL)
            draw_rtl(d, (right - 62 * SS, cy - text_h(d, it, f_item, content_w - 96 * SS, 2) / 2),
                     it, f_item, INK, content_w - 96 * SS, 2)
            y += h + gap * SS

    elif kind == "terms":
        f_head = font("bold", 38)
        draw_rtl(d, (right, m), scene["title"], f_head, INK, content_w, 1)
        items = scene.get("items", [])
        gap = 14
        pad = 16 * SS

        def heights(size):
            ft, fm = font("bold", size), font("regular", int(size * 0.86))
            return [(text_h(d, t, ft, content_w - 48 * SS, 1)
                     + text_h(d, mean, fm, content_w - 48 * SS, 2) + 2 * pad) / SS
                    for t, mean in items]

        size, count = _fit_list(d, items, None, [32, 30, 28, 26, 24], heights,
                                avail_h / SS, gap)
        ft, fm = font("bold", size), font("regular", int(size * 0.86))
        hs = [(text_h(d, t, ft, content_w - 48 * SS, 1)
               + text_h(d, mean, fm, content_w - 48 * SS, 2) + 2 * pad) for t, mean in items[:count]]
        block = sum(hs) + gap * SS * (count - 1)
        y = body_top + max(0, (avail_h - block) / 2)
        for (term, meaning), h in zip(items[:count], hs):
            rounded(d, [m, y, right, y + h], radius=16 * SS, fill=CARD,
                    outline=CARD_BORDER, width=2 * SS)
            yy = y + pad
            yy = draw_rtl(d, (right - 24 * SS, yy), term, ft, TEAL_SOFT, content_w - 48 * SS, 1)
            draw_rtl(d, (right - 24 * SS, yy + 2 * SS), meaning, fm, INK, content_w - 48 * SS, 2)
            y += h + gap * SS

    elif kind in ("quiz_q", "quiz_a"):
        is_answer = kind == "quiz_a"
        label = "الإجابة" if is_answer else "سؤال سريع"
        fill = (20, 184, 166, 240) if is_answer else (245, 158, 11, 240)
        q_font = font("semibold", 30 if is_answer else 38)
        q_h = text_h(d, scene["title"], q_font, content_w, 3)
        options = scene.get("options", [])[:4]
        rows: list[tuple[str, bool]] = []
        answer = (scene.get("answer") or "").strip()
        for opt in options:
            rows.append((opt, bool(answer) and _same(opt, answer)))
        if is_answer and not rows and scene.get("body"):
            rows = [(scene["body"], True)]

        row_font = font("regular", 28)
        row_h = 62 * SS
        gap = 12 * SS
        block = q_h + 30 * SS + len(rows) * (row_h + gap) + 60 * SS
        y = body_top + max(0, (avail_h - block) / 2)
        y = _badge(d, right, y, label, fill, (6, 24, 23) if is_answer else (34, 22, 4)) + 14 * SS
        y = draw_rtl(d, (right, y), scene["title"], q_font,
                     MUTED if is_answer else INK, content_w, 3)
        y += 30 * SS
        for text, correct in rows:
            box_fill = (16, 78, 70, 235) if correct else CARD
            border = (20, 184, 166, 200) if correct else CARD_BORDER
            rounded(d, [m, y, right, y + row_h], radius=14 * SS, fill=box_fill,
                    outline=border, width=3 * SS if correct else 2 * SS)
            draw_rtl(d, (right - 28 * SS, y + (row_h - line_height(row_font)) / 2),
                     text, row_font, TEAL_SOFT if correct else INK, content_w - 56 * SS, 1)
            if correct:
                d.ellipse([m + 18 * SS, y + row_h / 2 - 9 * SS, m + 36 * SS,
                           y + row_h / 2 + 9 * SS], fill=TEAL)
            y += row_h + gap

    elif kind == "mindmap":
        draw_rtl(d, (right, m), scene["title"], font("bold", 34), INK, content_w, 1)
        draw_mindmap(d, scene.get("root", ""), scene.get("items", []))

    else:  # plain explanation section
        f_head = font("bold", 44)
        y = draw_rtl(d, (right, m), scene["title"], f_head, INK, content_w, 2)
        d.rounded_rectangle([right - 84 * SS, y + 10 * SS, right, y + 15 * SS],
                            radius=3 * SS, fill=TEAL)
        body = scene.get("body", "")
        f_body = font("regular", 34)
        while f_body.size > 26 * SS and text_h(d, body, f_body, content_w, 8) > avail_h - 30 * SS:
            f_body = font("regular", int(f_body.size / SS) - 2)
        _centered(d, body, f_body, INK, content_w, 8, body_top + 20 * SS, avail_h - 30 * SS,
                  right_edge=right)

    out_dir.mkdir(parents=True, exist_ok=True)
    bg_p = out_dir / f"scene_{index:02d}_bg.png"
    tx_p = out_dir / f"scene_{index:02d}_text.png"
    ov_p = out_dir / f"scene_{index:02d}_overlay.png"
    background(kind).save(bg_p, "PNG")
    img.save(tx_p, "PNG")
    overlay_layer(index, total).save(ov_p, "PNG")
    return {"bg": str(bg_p), "text": str(tx_p), "overlay": str(ov_p)}


def _same(a: str, b: str) -> bool:
    na = re.sub(r"[\s\.،؛!؟]+", "", str(a)).strip()
    nb = re.sub(r"[\s\.،؛!؟]+", "", str(b)).strip()
    return bool(na) and (na == nb or na in nb or nb in na)


def draw_mindmap(d: ImageDraw.ImageDraw, root: str, branches: list[str]):
    """Simple RTL mindmap: root pill in the middle, branches in two columns."""
    branches = [b for b in branches if b][:6]
    if not root and not branches:
        return
    cx, cy = CW / 2, CH / 2 + 34 * SS
    f_root = font("bold", 33)
    f_b = font("regular", 24)

    root_w = min(d.textlength(root, font=f_root, direction="rtl", language="ar") + 80 * SS,
                 CW * 0.52)
    root_h = 88 * SS
    rounded(d, [cx - root_w / 2, cy - root_h / 2, cx + root_w / 2, cy + root_h / 2],
            radius=root_h / 2, fill=(20, 184, 166, 240))
    draw_rtl(d, (cx + root_w / 2 - 40 * SS, cy - line_height(f_root) / 2), root,
             f_root, (6, 24, 23), root_w - 80 * SS, 1)

    right_col = [b for i, b in enumerate(branches) if i % 2 == 0]
    left_col = [b for i, b in enumerate(branches) if i % 2 == 1]
    for col, side in ((right_col, 1), (left_col, -1)):
        if not col:
            continue
        col_x = cx + side * (CW * 0.295)
        gap = min(CH * 0.60 / max(len(col), 1), 150 * SS)
        top = cy - (len(col) - 1) * gap / 2
        for j, b in enumerate(col):
            by = top + j * gap
            bw = min(d.textlength(b, font=f_b, direction="rtl", language="ar") + 52 * SS,
                     CW * 0.33)
            bh = 64 * SS
            box_l, box_r = col_x - bw / 2, col_x + bw / 2
            d.line([(cx + side * root_w / 2, cy), (box_r if side < 0 else box_l, by)],
                   fill=(20, 184, 166, 150), width=3 * SS, joint="curve")
            rounded(d, [box_l, by - bh / 2, box_r, by + bh / 2], radius=14 * SS,
                    fill=CARD, outline=CARD_BORDER, width=2 * SS)
            draw_rtl(d, (box_r - 22 * SS, by - line_height(f_b) / 2), b,
                     f_b, INK, bw - 40 * SS, 2)
