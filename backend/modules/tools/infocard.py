# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------
"""Standalone info-card image renderer for the narrative video workflow.

This module renders KEY INFORMATION (titles, bullet points, comparison
tables, timelines, big stats and pulled quotes) as clean, dark-themed PNG
"info cards" that can be dropped onto a narrated explainer video. Unlike mood
imagery, these cards put real, legible information *on screen*.

It is fully self-contained: the only hard dependency is Pillow. A CJK-capable
TrueType/OpenType font is discovered at runtime so Chinese text renders without
"tofu" boxes; if no CJK font is present the renderer degrades gracefully to a
Latin fallback (and logs a warning) instead of crashing.

Public API
----------
- ``resolve_cjk_font(preferred=None) -> Optional[str]``
      Locate a CJK-capable font file on this machine.
- ``render_info_card(spec, out_path, size=(1280, 720)) -> Optional[str]``
      Render ``spec`` to ``out_path``; returns the path, or ``None`` on failure
      (fail-safe — the caller can fall back to plain imagery).
- ``render_info_card_video(spec, out_path, duration, fps=24, size=..., ken_burns=False) -> Optional[str]``
      Optional convenience: turn a still card into a short clip via moviepy 2.x
      (subtle Ken Burns zoom optional). Falls back to writing the PNG if moviepy
      is unavailable.

spec schema (dispatched on ``spec['type']``)
--------------------------------------------
All string fields accept Chinese + English + digits.

    # 1. Chapter / section card
    {'type': 'title',
     'title': str,                 # large centered title (required)
     'subtitle': str,   # optional  smaller line under the title
     'kicker': str}     # optional  small eyebrow line above the title

    # 2. Key takeaways
    {'type': 'bullets',
     'heading': str,               # section heading (required)
     'items': [str, ...],          # up to ~6 bullet strings (required)
     'ordered': bool}   # optional  True -> numbered, False/absent -> dotted

    # 3. Comparison / data table
    {'type': 'table',
     'heading': str,               # section heading (required)
     'columns': [str, ...],        # 2..N column headers (required)
     'rows': [[str, ...], ...]}    # each row: len == len(columns) (required)

    # 4. Vertical timeline
    {'type': 'timeline',
     'heading': str,               # section heading (required)
     'events': [{'time': str, 'label': str}, ...]}   # ordered events (required)

    # 5. Big stat (nice-to-have)
    {'type': 'stat',
     'value': str,                 # the big number / stat (required)
     'caption': str}    # optional  caption under the stat

    # 6. Pulled quote (nice-to-have)
    {'type': 'quote',
     'text': str,                  # the quote body (required)
     'attribution': str}  # optional attribution line

Optional keys accepted by every spec:
    'footer': str      # branding / source line rendered bottom-left
    'accent': str      # hex accent color, e.g. '#4FA3FF' (overrides theme)

The output is deterministic: the same spec + size always produces the same PNG.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from typing import List, Optional, Sequence, Tuple

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception as exc:  # pragma: no cover - Pillow is a hard dependency
    raise ImportError("infocard requires Pillow (PIL)") from exc

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Theme (dark, on-brand)
# ---------------------------------------------------------------------------
BG_TOP = (13, 17, 28)        # deep navy, top of the vertical gradient
BG_BOTTOM = (7, 9, 16)       # near-black, bottom of the gradient
FG_PRIMARY = (238, 242, 250)  # high-contrast light text
FG_SECONDARY = (168, 178, 196)  # muted secondary text
FG_MUTED = (110, 120, 138)   # captions / footer
ACCENT = (79, 163, 255)      # subtle blue accent
ACCENT_SOFT = (36, 60, 96)   # accent used for fills (zebra header, timeline dots)
ROW_ZEBRA = (20, 26, 40)     # alternate table row fill
ROW_BASE = (14, 19, 30)      # base table row fill
CARD_LINE = (40, 50, 70)     # hairline separators

# ---------------------------------------------------------------------------
# Font discovery
# ---------------------------------------------------------------------------
# Candidate CJK-capable font paths, tried in order. The path that was verified
# to work on the build machine (Noto Sans CJK SC downloaded to ~/.fonts) is
# baked in near the top of the list. This list is intentionally broad so the
# module works across environments without hardcoding a single path.
_CJK_CANDIDATES: List[str] = [
    os.path.expanduser("~/.fonts/NotoSansSC-Regular.otf"),
    os.path.expanduser("~/.fonts/NotoSansSC-Bold.otf"),
    os.path.expanduser("~/.local/share/fonts/NotoSansSC-Regular.otf"),
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/source-han-sans/SourceHanSansSC-Regular.otf",
    "/usr/share/fonts/adobe-source-han-sans/SourceHanSansSC-Regular.otf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/wenquanyi/wqy-zenhei/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/fonts/truetype/droid/DroidSansFallback.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
]

# Bold companions to try when a bold weight is requested. Keyed by the regular
# path so we can prefer a real bold face over faux-bold synthesis.
_BOLD_MAP = {
    os.path.expanduser("~/.fonts/NotoSansSC-Regular.otf"):
        os.path.expanduser("~/.fonts/NotoSansSC-Bold.otf"),
    os.path.expanduser("~/.local/share/fonts/NotoSansSC-Regular.otf"):
        os.path.expanduser("~/.local/share/fonts/NotoSansSC-Bold.otf"),
}

# Latin-only fallbacks (used only if NO CJK font can be found).
_LATIN_FALLBACKS: List[str] = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]

# A few CJK probe characters used to confirm real glyph coverage.
_CJK_PROBE = "国蒸馏序幕"

_RESOLVED_CACHE: dict = {}


def _font_has_cjk(path: str) -> bool:
    """Return True if the font at ``path`` actually renders CJK glyphs.

    We render a probe character and check the rasterised glyph is non-empty.
    Missing glyphs (tofu) either fail to load or produce an empty bbox.
    """
    try:
        font = ImageFont.truetype(path, 48)
        for ch in _CJK_PROBE:
            bbox = font.getmask(ch).getbbox()
            if bbox is not None and (bbox[2] - bbox[0]) > 4 and (bbox[3] - bbox[1]) > 4:
                return True
        return False
    except Exception:
        return False


def _fc_query_cjk() -> List[str]:
    """Query fontconfig (``fc-list``/``fc-match``) for CJK font files.

    Best-effort and never raises. Returns a list of candidate file paths.
    """
    paths: List[str] = []
    fc_list = shutil.which("fc-list")
    if fc_list:
        try:
            out = subprocess.run(
                [fc_list, ":lang=zh", "file"],
                capture_output=True, text=True, timeout=8,
            ).stdout
            for line in out.splitlines():
                p = line.split(":", 1)[0].strip()
                if p and os.path.isfile(p):
                    paths.append(p)
        except Exception:
            pass
    fc_match = shutil.which("fc-match")
    if fc_match:
        for query in (":lang=zh", "sans:lang=zh"):
            try:
                out = subprocess.run(
                    [fc_match, "-f", "%{file}", query],
                    capture_output=True, text=True, timeout=8,
                ).stdout.strip()
                if out and os.path.isfile(out):
                    paths.append(out)
            except Exception:
                pass
    return paths


def resolve_cjk_font(preferred: Optional[str] = None) -> Optional[str]:
    """Locate a CJK-capable font file on this machine.

    Search order:
      1. ``preferred`` (if given and it actually has CJK glyphs).
      2. The baked-in candidate list (common install locations).
      3. ``fc-list``/``fc-match`` fontconfig queries.

    Returns an absolute path to a verified CJK font, or ``None`` if none is
    found (the caller should fall back to a Latin font). Result is cached.
    """
    cache_key = preferred or "__default__"
    if cache_key in _RESOLVED_CACHE:
        return _RESOLVED_CACHE[cache_key]

    ordered: List[str] = []
    if preferred:
        ordered.append(preferred)
    ordered.extend(_CJK_CANDIDATES)

    result: Optional[str] = None
    for path in ordered:
        if path and os.path.isfile(path) and _font_has_cjk(path):
            result = path
            break

    if result is None:
        for path in _fc_query_cjk():
            if _font_has_cjk(path):
                result = path
                break

    if result is None:
        logger.warning(
            "infocard: no CJK-capable font found; Chinese text may render as "
            "empty boxes. Install e.g. Noto Sans CJK / WenQuanYi, or place a "
            "CJK .otf/.ttf in ~/.fonts."
        )

    _RESOLVED_CACHE[cache_key] = result
    return result


def _resolve_base_font() -> Optional[str]:
    """Return the base font path: a CJK font if available, else a Latin one."""
    cjk = resolve_cjk_font()
    if cjk:
        return cjk
    for p in _LATIN_FALLBACKS:
        if os.path.isfile(p):
            return p
    return None


def _load_font(size: int, bold: bool = False):
    """Load a PIL font at ``size``, preferring a real bold face when asked.

    Never raises: on any failure returns Pillow's built-in bitmap font so a
    card can still be produced.
    """
    base = _resolve_base_font()
    if base is None:
        return ImageFont.load_default()
    path = base
    if bold:
        path = _BOLD_MAP.get(base, base)
        if not os.path.isfile(path):
            path = base
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        try:
            return ImageFont.truetype(base, size)
        except Exception:
            return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Text measurement + wrapping helpers
# ---------------------------------------------------------------------------
def _text_size(draw: "ImageDraw.ImageDraw", text: str, font) -> Tuple[int, int]:
    """Return (width, height) of ``text`` under ``font`` (handles empty)."""
    if not text:
        return (0, 0)
    bbox = draw.textbbox((0, 0), text, font=font)
    return (bbox[2] - bbox[0], bbox[3] - bbox[1])


def _wrap_text(
    draw: "ImageDraw.ImageDraw", text: str, font, max_width: int
) -> List[str]:
    """Wrap ``text`` to ``max_width`` pixels.

    Wraps on spaces for Latin-ish runs and per-character for CJK (which has no
    spaces), so mixed Chinese/English/digits all fit. Always returns >= 1 line.
    """
    text = "" if text is None else str(text)
    if not text:
        return [""]
    lines: List[str] = []
    current = ""

    def _fits(s: str) -> bool:
        return _text_size(draw, s, font)[0] <= max_width

    # Tokenise: keep spaces attached so ASCII words wrap on whitespace while
    # CJK characters (each its own token) wrap freely.
    tokens: List[str] = []
    buf = ""
    for ch in text:
        if ord(ch) > 0x2E7F:  # CJK / fullwidth range -> break-anywhere
            if buf:
                tokens.append(buf)
                buf = ""
            tokens.append(ch)
        elif ch == " ":
            buf += ch
            tokens.append(buf)
            buf = ""
        else:
            buf += ch
    if buf:
        tokens.append(buf)

    for tok in tokens:
        trial = current + tok
        if _fits(trial) or not current:
            current = trial
        else:
            lines.append(current.rstrip())
            current = tok.lstrip() if tok == " " else tok
        # Hard-break a single token longer than the line (very long word/URL).
        while not _fits(current) and len(current) > 1:
            cut = len(current)
            while cut > 1 and not _fits(current[:cut]):
                cut -= 1
            lines.append(current[:cut])
            current = current[cut:]
    if current.strip() or not lines:
        lines.append(current.rstrip())
    return lines


def _fit_font(
    draw: "ImageDraw.ImageDraw",
    text: str,
    max_width: int,
    max_height: int,
    start_size: int,
    min_size: int,
    bold: bool = False,
    line_spacing: float = 1.15,
) -> Tuple["ImageFont.FreeTypeFont", List[str], int]:
    """Auto-shrink font so wrapped ``text`` fits within (max_width, max_height).

    Returns (font, wrapped_lines, line_height). Shrinks from ``start_size`` down
    to ``min_size``; if it still overflows at ``min_size`` the smallest size is
    used (the box clips minimally rather than crashing).
    """
    size = start_size
    font = _load_font(size, bold=bold)
    lines = _wrap_text(draw, text, font, max_width)
    while size > min_size:
        font = _load_font(size, bold=bold)
        lines = _wrap_text(draw, text, font, max_width)
        line_h = int(_text_size(draw, "Ag国", font)[1] * line_spacing) + 2
        if line_h * len(lines) <= max_height:
            break
        size -= 2
    font = _load_font(size, bold=bold)
    lines = _wrap_text(draw, text, font, max_width)
    line_h = int(_text_size(draw, "Ag国", font)[1] * line_spacing) + 2
    return font, lines, line_h


def _draw_wrapped(
    draw: "ImageDraw.ImageDraw",
    lines: Sequence[str],
    x: int,
    y: int,
    font,
    fill,
    line_h: int,
    center_width: Optional[int] = None,
) -> int:
    """Draw wrapped ``lines`` starting at (x, y). Returns the y after the block.

    If ``center_width`` is given, each line is horizontally centered within a
    box of that width starting at ``x``.
    """
    cy = y
    for line in lines:
        lx = x
        if center_width is not None:
            w = _text_size(draw, line, font)[0]
            lx = x + (center_width - w) // 2
        draw.text((lx, cy), line, font=font, fill=fill)
        cy += line_h
    return cy


# ---------------------------------------------------------------------------
# Canvas helpers
# ---------------------------------------------------------------------------
def _make_canvas(size: Tuple[int, int], accent: Tuple[int, int, int]) -> "Image.Image":
    """Create the base dark card canvas with a subtle vertical gradient."""
    w, h = size
    img = Image.new("RGB", (w, h), BG_BOTTOM)
    top = BG_TOP
    bot = BG_BOTTOM
    px = img.load()
    for y in range(h):
        t = y / max(1, h - 1)
        r = int(top[0] + (bot[0] - top[0]) * t)
        g = int(top[1] + (bot[1] - top[1]) * t)
        b = int(top[2] + (bot[2] - top[2]) * t)
        for x in range(w):
            px[x, y] = (r, g, b)
    return img


def _parse_accent(spec: dict) -> Tuple[int, int, int]:
    """Return the accent color, honoring an optional ``spec['accent']`` hex."""
    val = spec.get("accent")
    if isinstance(val, str) and val.startswith("#") and len(val) == 7:
        try:
            return (int(val[1:3], 16), int(val[3:5], 16), int(val[5:7], 16))
        except Exception:
            return ACCENT
    return ACCENT


def _draw_frame(
    draw: "ImageDraw.ImageDraw",
    size: Tuple[int, int],
    accent: Tuple[int, int, int],
    footer: Optional[str],
    top_bar: bool = True,
) -> None:
    """Draw the shared accent bar + optional footer/branding line.

    ``top_bar`` is drawn for heading-based cards (bullets/table/timeline);
    centered layouts (title/stat/quote) draw their own accent and pass False.
    """
    w, h = size
    margin = int(w * 0.055)
    if top_bar:
        # Top-left accent bar.
        draw.rectangle([margin, int(h * 0.11), margin + int(w * 0.05), int(h * 0.115)],
                       fill=accent)
    if footer:
        f = _load_font(max(14, int(h * 0.025)))
        draw.text((margin, h - int(h * 0.06)), footer, font=f, fill=FG_MUTED)


# ---------------------------------------------------------------------------
# Card renderers (one per type)
# ---------------------------------------------------------------------------
def _render_title(img, draw, spec, size, accent):
    w, h = size
    margin = int(w * 0.09)
    content_w = w - 2 * margin
    kicker = spec.get("kicker")
    title = str(spec.get("title", ""))
    subtitle = spec.get("subtitle")

    blocks = []  # (lines, font, line_h, fill, gap_after)
    if kicker:
        kf = _load_font(max(18, int(h * 0.033)), bold=True)
        klines = _wrap_text(draw, str(kicker).upper(), kf, content_w)
        kh = _text_size(draw, "Ag国", kf)[1] + 6
        blocks.append((klines, kf, kh, accent, int(h * 0.04)))
    tf, tlines, tlh = _fit_font(
        draw, title, content_w, int(h * 0.42),
        start_size=int(h * 0.11), min_size=int(h * 0.045), bold=True, line_spacing=1.12,
    )
    blocks.append((tlines, tf, tlh, FG_PRIMARY, int(h * 0.035)))
    if subtitle:
        sf, slines, slh = _fit_font(
            draw, str(subtitle), content_w, int(h * 0.22),
            start_size=int(h * 0.045), min_size=int(h * 0.028), line_spacing=1.2,
        )
        blocks.append((slines, sf, slh, FG_SECONDARY, 0))

    total_h = sum(lh * len(ls) + gap for (ls, f, lh, fill, gap) in blocks)
    y = (h - total_h) // 2
    for (lines, font, line_h, fill, gap) in blocks:
        y = _draw_wrapped(draw, lines, margin, y, font, fill, line_h, center_width=content_w)
        y += gap
    # Centered accent underline beneath the title block.
    uy = (h - total_h) // 2 - int(h * 0.03)
    draw.rectangle([w // 2 - int(w * 0.04), uy, w // 2 + int(w * 0.04), uy + max(3, int(h * 0.005))],
                   fill=accent)


def _render_heading(draw, spec, size, accent, margin) -> int:
    """Draw a section heading (used by bullets/table/timeline). Returns y below."""
    w, h = size
    content_w = w - 2 * margin
    heading = str(spec.get("heading", ""))
    hf, hlines, hlh = _fit_font(
        draw, heading, content_w, int(h * 0.24),
        start_size=int(h * 0.072), min_size=int(h * 0.038), bold=True, line_spacing=1.1,
    )
    y = int(h * 0.12)
    y = _draw_wrapped(draw, hlines, margin, y, hf, FG_PRIMARY, hlh)
    y += int(h * 0.02)
    draw.rectangle([margin, y, margin + int(w * 0.10), y + max(3, int(h * 0.006))], fill=accent)
    return y + int(h * 0.045)


def _render_bullets(img, draw, spec, size, accent):
    w, h = size
    margin = int(w * 0.09)
    top = _render_heading(draw, spec, size, accent, margin)
    items = [str(x) for x in (spec.get("items") or [])][:6]
    ordered = bool(spec.get("ordered"))
    if not items:
        return
    avail_h = int(h * 0.82) - top
    content_w = w - 2 * margin
    bullet_w = int(w * 0.05)
    text_w = content_w - bullet_w
    # Auto-shrink so all bullets fit vertically.
    size_px = int(h * 0.05)
    min_px = int(h * 0.028)
    while size_px > min_px:
        font = _load_font(size_px)
        line_h = int(_text_size(draw, "Ag国", font)[1] * 1.25) + 2
        wrapped = [_wrap_text(draw, it, font, text_w) for it in items]
        total = sum(len(wl) * line_h for wl in wrapped) + (len(items) - 1) * int(h * 0.028)
        if total <= avail_h:
            break
        size_px -= 2
    font = _load_font(size_px)
    line_h = int(_text_size(draw, "Ag国", font)[1] * 1.25) + 2
    gap = int(h * 0.028)
    y = top
    for i, it in enumerate(items):
        lines = _wrap_text(draw, it, font, text_w)
        if ordered:
            marker = f"{i + 1}."
            mf = _load_font(size_px, bold=True)
            draw.text((margin, y), marker, font=mf, fill=accent)
        else:
            r = max(4, int(size_px * 0.14))
            cy = y + line_h // 2
            draw.ellipse([margin + int(w * 0.008) - r, cy - r,
                          margin + int(w * 0.008) + r, cy + r], fill=accent)
        y = _draw_wrapped(draw, lines, margin + bullet_w, y, font, FG_PRIMARY, line_h)
        y += gap


def _render_table(img, draw, spec, size, accent):
    w, h = size
    margin = int(w * 0.07)
    top = _render_heading(draw, spec, size, accent, margin)
    columns = [str(c) for c in (spec.get("columns") or [])]
    rows = [[str(c) for c in r] for r in (spec.get("rows") or [])]
    if not columns:
        return
    ncol = len(columns)
    table_w = w - 2 * margin
    col_w = table_w // ncol
    avail_h = int(h * 0.86) - top
    nrows = len(rows) + 1  # + header
    row_h = max(int(h * 0.05), min(int(h * 0.11), avail_h // max(1, nrows)))
    # Font sized so a typical cell fits within a column.
    cell_px = int(row_h * 0.42)
    cell_px = max(int(h * 0.024), min(cell_px, int(h * 0.045)))
    font = _load_font(cell_px)
    hfont = _load_font(cell_px, bold=True)
    pad = int(col_w * 0.06)

    def _clip(text, fnt):
        # Shrink single-cell text to one line if possible, else truncate.
        lines = _wrap_text(draw, text, fnt, col_w - 2 * pad)
        return lines[:2]

    y = top
    # Header row.
    draw.rectangle([margin, y, margin + col_w * ncol, y + row_h], fill=ACCENT_SOFT)
    for c in range(ncol):
        cx = margin + c * col_w + pad
        clines = _clip(columns[c], hfont)
        ch = _text_size(draw, "Ag国", hfont)[1]
        cy = y + (row_h - ch * len(clines)) // 2
        for ln in clines:
            draw.text((cx, cy), ln, font=hfont, fill=FG_PRIMARY)
            cy += ch + 2
    y += row_h
    # Body rows (zebra).
    for ri, row in enumerate(rows):
        fill = ROW_ZEBRA if ri % 2 == 0 else ROW_BASE
        draw.rectangle([margin, y, margin + col_w * ncol, y + row_h], fill=fill)
        for c in range(ncol):
            val = row[c] if c < len(row) else ""
            fg = FG_PRIMARY if c == 0 else FG_SECONDARY
            cx = margin + c * col_w + pad
            clines = _clip(val, font)
            ch = _text_size(draw, "Ag国", font)[1]
            cy = y + (row_h - ch * len(clines)) // 2
            for ln in clines:
                draw.text((cx, cy), ln, font=font, fill=fg)
                cy += ch + 2
        y += row_h
    # Column separators + outer border.
    bottom = top + row_h * nrows
    for c in range(1, ncol):
        lx = margin + c * col_w
        draw.line([(lx, top), (lx, bottom)], fill=CARD_LINE, width=1)
    draw.rectangle([margin, top, margin + col_w * ncol, bottom], outline=CARD_LINE, width=1)


def _render_timeline(img, draw, spec, size, accent):
    w, h = size
    margin = int(w * 0.09)
    top = _render_heading(draw, spec, size, accent, margin)
    events = spec.get("events") or []
    events = [e for e in events if isinstance(e, dict)]
    if not events:
        return
    avail_h = int(h * 0.84) - top
    n = len(events)
    slot = avail_h // n
    rail_x = margin + int(w * 0.03)
    time_w = int(w * 0.20)
    label_x = rail_x + int(w * 0.05)
    label_w = w - margin - label_x
    # Vertical rail.
    draw.line([(rail_x, top + slot // 2), (rail_x, top + slot * (n - 1) + slot // 2)],
              fill=CARD_LINE, width=2)
    tf = _load_font(max(int(h * 0.03), min(int(h * 0.04), slot // 4)), bold=True)
    for i, ev in enumerate(events):
        cy = top + i * slot + slot // 2
        # Dot.
        r = max(6, int(h * 0.012))
        draw.ellipse([rail_x - r, cy - r, rail_x + r, cy + r], fill=accent)
        draw.ellipse([rail_x - r - 3, cy - r - 3, rail_x + r + 3, cy + r + 3],
                     outline=ACCENT_SOFT, width=1)
        time_txt = str(ev.get("time", ""))
        label_txt = str(ev.get("label", ""))
        # Time label above, main label wrapped below the dot line.
        draw.text((label_x, cy - int(slot * 0.36)), time_txt, font=tf, fill=accent)
        lf, llines, llh = _fit_font(
            draw, label_txt, label_w, int(slot * 0.55),
            start_size=int(h * 0.04), min_size=int(h * 0.024), line_spacing=1.12,
        )
        _draw_wrapped(draw, llines, label_x, cy - int(slot * 0.04), lf, FG_PRIMARY, llh)


def _render_stat(img, draw, spec, size, accent):
    w, h = size
    margin = int(w * 0.09)
    content_w = w - 2 * margin
    value = str(spec.get("value", ""))
    caption = spec.get("caption")
    vf, vlines, vlh = _fit_font(
        draw, value, content_w, int(h * 0.5),
        start_size=int(h * 0.28), min_size=int(h * 0.08), bold=True, line_spacing=1.05,
    )
    blocks = [(vlines, vf, vlh, accent, int(h * 0.04))]
    if caption:
        cf, clines, clh = _fit_font(
            draw, str(caption), content_w, int(h * 0.24),
            start_size=int(h * 0.05), min_size=int(h * 0.028), line_spacing=1.2,
        )
        blocks.append((clines, cf, clh, FG_SECONDARY, 0))
    total = sum(lh * len(ls) + gap for (ls, f, lh, fill, gap) in blocks)
    y = (h - total) // 2
    for (lines, font, line_h, fill, gap) in blocks:
        y = _draw_wrapped(draw, lines, margin, y, font, fill, line_h, center_width=content_w)
        y += gap


def _render_quote(img, draw, spec, size, accent):
    w, h = size
    margin = int(w * 0.11)
    content_w = w - 2 * margin
    text = str(spec.get("text", ""))
    attribution = spec.get("attribution")
    # Big opening quote mark.
    qf = _load_font(int(h * 0.22), bold=True)
    draw.text((margin - int(w * 0.02), int(h * 0.14)), "\u201c", font=qf, fill=ACCENT_SOFT)
    tf, tlines, tlh = _fit_font(
        draw, text, content_w, int(h * 0.5),
        start_size=int(h * 0.07), min_size=int(h * 0.035), line_spacing=1.3,
    )
    total = tlh * len(tlines)
    y = (h - total) // 2
    y = _draw_wrapped(draw, tlines, margin, y, tf, FG_PRIMARY, tlh)
    if attribution:
        af = _load_font(int(h * 0.035))
        y += int(h * 0.04)
        draw.text((margin, y), f"\u2014 {attribution}", font=af, fill=FG_SECONDARY)


_DISPATCH = {
    "title": _render_title,
    "bullets": _render_bullets,
    "table": _render_table,
    "timeline": _render_timeline,
    "stat": _render_stat,
    "quote": _render_quote,
}


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------
def render_info_card(
    spec: dict,
    out_path: str,
    size: Tuple[int, int] = (1280, 720),
) -> Optional[str]:
    """Render an info card described by ``spec`` to ``out_path``.

    Args:
        spec: A dict with a ``type`` key; see the module docstring for the full
            schema of each card type ('title', 'bullets', 'table', 'timeline',
            'stat', 'quote').
        out_path: Destination PNG path. Parent dirs are created if needed.
        size: (width, height) in pixels. Defaults to 16:9 1280x720.

    Returns:
        The written ``out_path`` on success, or ``None`` on any failure
        (fail-safe — the caller can fall back to plain imagery). Output is
        deterministic for a given (spec, size).
    """
    try:
        if not isinstance(spec, dict):
            logger.warning("infocard: spec must be a dict, got %r", type(spec))
            return None
        ctype = spec.get("type")
        renderer = _DISPATCH.get(ctype)
        if renderer is None:
            logger.warning("infocard: unknown card type %r", ctype)
            return None
        w, h = int(size[0]), int(size[1])
        if w < 64 or h < 64:
            logger.warning("infocard: size too small %r", size)
            return None

        accent = _parse_accent(spec)
        img = _make_canvas((w, h), accent)
        draw = ImageDraw.Draw(img)
        centered = ctype in ("title", "stat", "quote")
        _draw_frame(draw, (w, h), accent, spec.get("footer"), top_bar=not centered)
        renderer(img, draw, spec, (w, h), accent)

        parent = os.path.dirname(os.path.abspath(out_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        img.save(out_path, "PNG")
        return out_path
    except Exception:
        logger.exception("infocard: failed to render card type=%r", spec.get("type") if isinstance(spec, dict) else None)
        return None


def render_info_card_video(
    spec: dict,
    out_path: str,
    duration: float,
    fps: int = 24,
    size: Tuple[int, int] = (1280, 720),
    ken_burns: bool = False,
) -> Optional[str]:
    """Render an info card and (optionally) turn it into a short video clip.

    Uses moviepy 2.x. If moviepy is unavailable, or ``out_path`` does not look
    like a video file, this degrades to writing the still PNG and returning
    that path (so N1/E1 can Ken-Burns it downstream). Fail-safe: returns
    ``None`` only if even the still render fails.

    Args:
        spec: Card spec (see :func:`render_info_card`).
        out_path: Destination video path (e.g. ``.mp4``).
        duration: Clip length in seconds.
        fps: Frames per second (default 24).
        size: (width, height) of the card / video.
        ken_burns: If True, apply a subtle slow zoom-in.

    Returns:
        The written video path, a fallback PNG path, or ``None`` on failure.
    """
    try:
        base, _ext = os.path.splitext(out_path)
        png_path = base + ".png"
        if render_info_card(spec, png_path, size=size) is None:
            return None
        try:
            from moviepy import ImageClip
        except Exception:
            logger.warning("infocard: moviepy unavailable; returning still PNG")
            return png_path

        clip = ImageClip(png_path).with_duration(float(duration))
        if ken_burns:
            try:
                clip = clip.resized(lambda t: 1.0 + 0.04 * (t / max(0.001, duration)))
                clip = clip.with_position("center")
            except Exception:
                logger.warning("infocard: ken_burns resize failed; using static clip")
        parent = os.path.dirname(os.path.abspath(out_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        clip.write_videofile(out_path, fps=fps, codec="libx264",
                             audio=False, logger=None)
        clip.close()
        return out_path
    except Exception:
        logger.exception("infocard: failed to render card video")
        return None


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------
if __name__ == "__main__":  # pragma: no cover
    import tempfile

    logging.basicConfig(level=logging.INFO)
    font_path = resolve_cjk_font()
    print("Resolved CJK font:", font_path or "NONE (Latin fallback)")

    out_dir = tempfile.gettempdir()
    specs = {
        "title": {
            "type": "title",
            "kicker": "序幕",
            "title": "国内大模型蒸馏风波",
            "subtitle": "加密思维链的失守与信任危机",
            "footer": "Artalor · 深度解读",
        },
        "bullets": {
            "type": "bullets",
            "heading": "关键事件回顾",
            "ordered": True,
            "items": [
                "多家国内团队被指控通过蒸馏窃取闭源模型的推理能力",
                "加密思维链（encrypted CoT）被绕过，历史 Blob 跨轮泄露",
                "Anthropic 与 OpenAI 相继收紧 API 访问与输出策略",
                "监管与学界呼吁建立可验证的模型溯源机制",
            ],
            "footer": "Artalor · 深度解读",
        },
        "table": {
            "type": "table",
            "heading": "OpenAI vs Anthropic 应对策略",
            "columns": ["维度", "OpenAI", "Anthropic"],
            "rows": [
                ["历史 Blob 跨轮", "丢弃", "保留"],
                ["思维链可见性", "隐藏", "加密"],
                ["API 速率限制", "收紧", "分级"],
                ["溯源水印", "试验中", "已部署"],
            ],
            "footer": "Artalor · 深度解读",
        },
        "timeline": {
            "type": "timeline",
            "heading": "事件时间线",
            "events": [
                {"time": "2026年1月", "label": "社区首次曝光蒸馏疑云"},
                {"time": "2026年2月", "label": "Anthropic 公开指控并收紧访问"},
                {"time": "2026年3月", "label": "OpenAI 调整思维链输出策略"},
                {"time": "2026年4月", "label": "多方启动模型溯源标准讨论"},
            ],
            "footer": "Artalor · 深度解读",
        },
        "stat": {
            "type": "stat",
            "value": "72%",
            "caption": "受访开发者认为蒸馏溯源难以举证",
            "footer": "Artalor · 深度解读",
        },
        "quote": {
            "type": "quote",
            "text": "当思维链可以被复制，模型的护城河就只剩下数据与信任。",
            "attribution": "某匿名一线研究员",
            "footer": "Artalor · 深度解读",
        },
    }

    for name, spec in specs.items():
        path = os.path.join(out_dir, f"infocard_selftest_{name}.png")
        result = render_info_card(spec, path)
        print(f"[{name}] -> {result}")
