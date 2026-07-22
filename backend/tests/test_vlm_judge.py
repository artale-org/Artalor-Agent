# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Offline-safe tests for the Replicate VLM judge backend (W2, Direction B).

These tests are fully offline: they exercise
:mod:`domain_components.critics.vlm_backend` string parsing, the config loader,
and the fail-safe contract of the Layer 2 critics — the actual Replicate call
(:func:`vlm_backend.judge_media`) is monkeypatched so **no network / key is
required**. A separate live check (guarded by an env flag) is provided at the
bottom for a one-off manual verification against real Qwen3-VL.

Run (offline):
    source backend/.venv/bin/activate
    python backend/tests/test_vlm_judge.py

Run (live, one real judge call — needs REPLICATE_API_TOKEN / .token):
    ARTALOR_LIVE_VLM=1 python backend/tests/test_vlm_judge.py <image_or_video_path>
"""

import os
import sys

# Make backend/ importable regardless of CWD.
_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from domain_components.critics import vlm_backend  # noqa: E402
from domain_components.critics import vlm_critic  # noqa: E402
from domain_components.critics.vlm_critic import (  # noqa: E402
    score_image_consistency,
    score_prompt_alignment,
    score_video_quality,
)


def test_parse_score() -> None:
    """The parser must extract / normalize a score from varied free text."""
    assert vlm_backend.parse_score("SCORE: 0.83\nREASON: good") == 0.83
    assert vlm_backend.parse_score("score = 0.5") == 0.5
    assert vlm_backend.parse_score("Score - .7 all good") == 0.7
    # Out-of-1 values on the SCORE line get normalized into [0,1].
    assert vlm_backend.parse_score("SCORE: 8") == 0.8
    assert vlm_backend.parse_score("SCORE: 85") == 0.85
    # x/10 and percentage fallbacks.
    assert vlm_backend.parse_score("I rate it 7/10 overall") == 0.7
    assert vlm_backend.parse_score("about 90% match") == 0.9
    # Clamping.
    assert vlm_backend.parse_score("SCORE: 1.4") == 1.0
    # Unparseable -> None (caller degrades to neutral).
    assert vlm_backend.parse_score("no numbers here at all") is None
    assert vlm_backend.parse_score("") is None
    print("  [ok] parse_score robust across SCORE/x10/percent/clamp/none")


def test_parse_critique_and_reason() -> None:
    text = "SCORE: 0.4\nREASON: strap color is wrong\nCRITIQUE: make the strap gold not silver"
    assert "gold" in vlm_backend.parse_critique(text)
    assert "strap" in vlm_backend.parse_reason(text)
    # 'none' critique means no actionable fix.
    text2 = "SCORE: 0.9\nREASON: looks great\nCRITIQUE: none"
    assert vlm_backend.parse_critique(text2).strip().lower() == "none"
    print("  [ok] parse_critique / parse_reason")


def test_config_defaults() -> None:
    cfg = vlm_backend.load_judge_config(force_reload=True)
    assert cfg.model  # non-empty
    # Verified default should be present (from baked-in default or config file).
    assert "qwen" in cfg.model.lower()
    assert cfg.temperature == 0.0
    assert cfg.max_new_tokens > 0
    # model_ref pins version when present.
    ref = cfg.model_ref()
    assert cfg.model in ref
    print("  [ok] config defaults:", cfg.model_ref(), "fallback=", cfg.fallback_ref())


def test_critics_parse_good_answer(monkeypatch) -> None:
    """With a mocked judge returning a good answer, critics score & pass."""
    def fake_judge(media, instruction, **kwargs):
        return "SCORE: 0.92\nREASON: matches well\nCRITIQUE: none"

    monkeypatch.setattr(vlm_backend, "judge_media", fake_judge)

    # score_image_consistency needs a real existing file to pass the media check.
    img = _tmp_png()
    crit = score_image_consistency(img, {"product_category": "bottle", "color_scheme": "blue"})
    assert crit.passed and not crit.degraded and crit.score == 0.92, crit.to_dict()

    align = score_prompt_alignment(img, "a blue bottle on a table")
    assert align.passed and not align.degraded and align.score == 0.92, align.to_dict()

    vid = _tmp_video()
    vq = score_video_quality(vid, "a bottle rotating slowly")
    assert vq.passed and not vq.degraded and vq.score == 0.92, vq.to_dict()
    os.remove(img)
    os.remove(vid)
    print("  [ok] critics parse a good mocked answer -> pass")


def test_critics_parse_bad_answer(monkeypatch) -> None:
    """A low mocked score fails the critic and produces a critique."""
    def fake_judge(media, instruction, **kwargs):
        return "SCORE: 0.20\nREASON: wrong scene\nCRITIQUE: add the described product"

    monkeypatch.setattr(vlm_backend, "judge_media", fake_judge)
    img = _tmp_png()
    align = score_prompt_alignment(img, "a red sports car on a highway")
    assert (not align.passed) and (not align.degraded), align.to_dict()
    assert align.critique, "expected an actionable critique"
    os.remove(img)
    print("  [ok] critics fail on low mocked score + emit critique")


def test_critics_failsafe_on_none(monkeypatch) -> None:
    """When the backend returns None (unreachable), critics degrade to neutral."""
    monkeypatch.setattr(vlm_backend, "judge_media", lambda *a, **k: None)
    img = _tmp_png()
    crit = score_image_consistency(img, {"product_category": "bottle"})
    assert crit.passed and crit.degraded, crit.to_dict()  # neutral fail-safe pass
    os.remove(img)
    print("  [ok] critics fail-safe to neutral pass when judge unreachable")


def test_critics_failsafe_unparseable(monkeypatch) -> None:
    """An unparseable answer must NOT trigger a false regeneration."""
    monkeypatch.setattr(vlm_backend, "judge_media", lambda *a, **k: "I cannot tell, sorry.")
    img = _tmp_png()
    align = score_prompt_alignment(img, "a red sports car")
    assert align.passed and align.degraded, align.to_dict()
    os.remove(img)
    print("  [ok] unparseable answer -> neutral pass (no false regen)")


# ---------------------------------------------------------------------------
# Tiny asset helpers
# ---------------------------------------------------------------------------

def _tmp_png() -> str:
    import tempfile
    from PIL import Image

    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    Image.new("RGB", (64, 64), (10, 20, 200)).save(path)
    return path


def _tmp_video() -> str:
    """Create a tiny 1s clip; fall back to an empty .mp4 if moviepy is missing."""
    import tempfile

    fd, path = tempfile.mkstemp(suffix=".mp4")
    os.close(fd)
    try:
        from moviepy.editor import ColorClip

        ColorClip(size=(64, 64), color=(10, 20, 200), duration=1).write_videofile(
            path, fps=8, codec="libx264", audio=False, logger=None
        )
    except Exception:
        # The critic only needs the file to exist; the judge is mocked here.
        with open(path, "wb") as handle:
            handle.write(b"\x00\x00\x00\x18ftypmp42")
    return path


# ---------------------------------------------------------------------------
# Minimal monkeypatch shim so this runs without pytest
# ---------------------------------------------------------------------------

class _MonkeyPatch:
    def __init__(self):
        self._undo = []

    def setattr(self, target, name, value):
        old = getattr(target, name)
        self._undo.append((target, name, old))
        setattr(target, name, value)

    def undo(self):
        for target, name, old in reversed(self._undo):
            setattr(target, name, old)
        self._undo.clear()


def _run(fn, *args):
    print(f"- {fn.__name__}")
    fn(*args)


def main() -> int:
    _run(test_parse_score)
    _run(test_parse_critique_and_reason)
    _run(test_config_defaults)
    for fn in (
        test_critics_parse_good_answer,
        test_critics_parse_bad_answer,
        test_critics_failsafe_on_none,
        test_critics_failsafe_unparseable,
    ):
        mp = _MonkeyPatch()
        try:
            print(f"- {fn.__name__}")
            fn(mp)
        finally:
            mp.undo()
    print("\nALL VLM-JUDGE OFFLINE TESTS PASSED")
    return 0


def live_check(media_path: str) -> int:
    """One real Qwen3-VL judge call (needs a Replicate token). Manual only."""
    is_video = media_path.lower().endswith((".mp4", ".mov", ".webm", ".mkv"))
    instruction = (
        "Describe what you see and rate overall visual quality.\n"
        "Answer as: SCORE: <0-1> then REASON: <sentence> then CRITIQUE: <fix or none>"
    )
    raw = vlm_backend.judge_media(media_path, instruction, is_video=is_video)
    print("RAW OUTPUT:\n", raw)
    print("PARSED SCORE:", vlm_backend.parse_score(raw or ""))
    return 0 if raw else 1


if __name__ == "__main__":
    if os.getenv("ARTALOR_LIVE_VLM") and len(sys.argv) > 1:
        raise SystemExit(live_check(sys.argv[1]))
    raise SystemExit(main())
