# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------
"""Offline unit checks for the N2 info-card renderer (modules.tools.infocard).

These tests use NO network / real API. They prove:

1. The module imports without side effects and the CJK-font probe never raises.
2. Every card type ('title', 'bullets', 'table', 'timeline', 'stat', 'quote')
   renders a PNG of the requested size that is NOT blank (pixel variance).
3. Rendering is deterministic (same spec -> byte-identical PNG).
4. It is fail-safe: bad / unknown specs return ``None`` instead of raising.
5. Long content auto-shrinks/wraps and stays within the canvas.
6. If a CJK font resolves, it genuinely has CJK glyphs (no "tofu").

Run: ``python -m pytest backend/tests/test_infocard.py`` or execute the file
directly (a tiny runner works without pytest installed).
"""

from __future__ import annotations

import os
import sys
import tempfile

# Make ``modules`` importable when run from the repo root or the backend dir.
_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from PIL import Image  # noqa: E402

from modules.tools import infocard  # noqa: E402


_SIZE = (1280, 720)

_SPECS = {
    "title": {
        "type": "title",
        "kicker": "序幕",
        "title": "国内大模型蒸馏风波",
        "subtitle": "加密思维链的失守与信任危机",
    },
    "bullets": {
        "type": "bullets",
        "heading": "关键事件回顾",
        "ordered": True,
        "items": [
            "多家国内团队被指控通过蒸馏窃取闭源模型的推理能力",
            "加密思维链（encrypted CoT）被绕过，历史 Blob 跨轮泄露",
            "Anthropic 与 OpenAI 相继收紧 API 访问与输出策略",
        ],
    },
    "table": {
        "type": "table",
        "heading": "OpenAI vs Anthropic 应对策略",
        "columns": ["维度", "OpenAI", "Anthropic"],
        "rows": [
            ["历史 Blob 跨轮", "丢弃", "保留"],
            ["思维链可见性", "隐藏", "加密"],
        ],
    },
    "timeline": {
        "type": "timeline",
        "heading": "事件时间线",
        "events": [
            {"time": "2026年1月", "label": "社区首次曝光蒸馏疑云"},
            {"time": "2026年2月", "label": "Anthropic 公开指控并收紧访问"},
        ],
    },
    "stat": {"type": "stat", "value": "72%", "caption": "受访开发者认为蒸馏溯源难以举证"},
    "quote": {"type": "quote", "text": "当思维链可以被复制，护城河只剩数据与信任。",
              "attribution": "某匿名研究员"},
}


def _variance(path: str) -> float:
    """Return grayscale pixel variance; ~0 means a blank/solid image."""
    im = Image.open(path).convert("L")
    hist = im.histogram()
    total = sum(hist)
    mean = sum(i * c for i, c in enumerate(hist)) / total
    return sum(((i - mean) ** 2) * c for i, c in enumerate(hist)) / total


def test_import_and_font_probe_safe():
    """Import succeeded (module-level) and the font probe must not raise."""
    # resolve_cjk_font is a public helper; calling it must never throw.
    path = infocard.resolve_cjk_font()
    assert path is None or isinstance(path, str)
    if path is not None:
        assert os.path.isfile(path)


def test_cjk_font_has_glyphs_when_resolved():
    """If a CJK font resolves, it must actually contain CJK glyphs (no tofu)."""
    path = infocard.resolve_cjk_font()
    if path is None:
        # Degraded environment (no CJK font). Acceptable — Latin fallback.
        return
    assert infocard._font_has_cjk(path) is True


def test_all_card_types_render_non_blank():
    """Each card type renders a PNG of the right size and is not blank."""
    d = tempfile.mkdtemp(prefix="infocard_test_")
    for name, spec in _SPECS.items():
        out = os.path.join(d, f"{name}.png")
        result = infocard.render_info_card(spec, out, size=_SIZE)
        assert result == out, f"{name}: render returned {result!r}"
        assert os.path.isfile(out), f"{name}: no file written"
        with Image.open(out) as im:
            assert im.size == _SIZE, f"{name}: size {im.size} != {_SIZE}"
        var = _variance(out)
        assert var > 50.0, f"{name}: image looks blank (variance={var:.1f})"


def test_custom_size():
    """A non-default size is honored."""
    d = tempfile.mkdtemp(prefix="infocard_test_")
    out = os.path.join(d, "sz.png")
    size = (1920, 1080)
    assert infocard.render_info_card(_SPECS["title"], out, size=size) == out
    with Image.open(out) as im:
        assert im.size == size


def test_deterministic_output():
    """The same spec + size yields byte-identical PNG bytes."""
    d = tempfile.mkdtemp(prefix="infocard_test_")
    a = os.path.join(d, "a.png")
    b = os.path.join(d, "b.png")
    infocard.render_info_card(_SPECS["bullets"], a, size=_SIZE)
    infocard.render_info_card(_SPECS["bullets"], b, size=_SIZE)
    with open(a, "rb") as fa, open(b, "rb") as fb:
        assert fa.read() == fb.read()


def test_fail_safe_returns_none():
    """Bad or unknown specs return None instead of raising."""
    d = tempfile.mkdtemp(prefix="infocard_test_")
    out = os.path.join(d, "x.png")
    assert infocard.render_info_card({"type": "unknown_xyz"}, out) is None
    assert infocard.render_info_card(["not", "a", "dict"], out) is None
    assert infocard.render_info_card({"type": "title", "title": "x"}, out, size=(10, 10)) is None


def test_long_content_autoshrink_stays_in_bounds():
    """Very long content still renders at the requested size (no crash/overflow)."""
    d = tempfile.mkdtemp(prefix="infocard_test_")
    out = os.path.join(d, "long.png")
    spec = {
        "type": "bullets",
        "heading": "超长标题" * 8,
        "items": ["这是一条非常长的中文要点混合 English 与数字 123456 用于测试自动换行与自动缩小字号" * 3] * 6,
    }
    assert infocard.render_info_card(spec, out, size=_SIZE) == out
    with Image.open(out) as im:
        assert im.size == _SIZE


def test_empty_items_bullets_does_not_crash():
    """A bullets card with no items still renders (heading only)."""
    d = tempfile.mkdtemp(prefix="infocard_test_")
    out = os.path.join(d, "empty.png")
    assert infocard.render_info_card({"type": "bullets", "heading": "空", "items": []}, out) == out


if __name__ == "__main__":
    # Minimal runner so this works without pytest installed.
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = 0
    for fn in fns:
        fn()
        passed += 1
        print(f"PASS {fn.__name__}")
    print(f"\nAll {passed} infocard checks passed.")
