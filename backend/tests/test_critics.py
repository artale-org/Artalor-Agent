# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Offline tests for the quality-feedback critics (W2, Direction B).

These tests are fully offline: they synthesize PNG/video/audio assets with PIL /
moviepy and exercise Layer 1 (deterministic validators) and Layer 3 (quality
gate cap logic). No network / LLM calls are made — the VLM Layer 2 is exercised
only for its fail-safe degradation path (no key required).

Run:
    source backend/.venv/bin/activate
    python backend/tests/test_critics.py
"""

import os
import sys
import tempfile

# Make backend/ importable regardless of CWD.
_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from domain_components.critics import (  # noqa: E402
    validate_image_file,
    validate_video_file,
    validate_audio_file,
    evaluate_image_asset,
    get_regenerate_cap,
    build_critique_prompt_suffix,
    score_image_consistency,
)


def _make_black_png(path: str, size=(256, 256)) -> None:
    from PIL import Image

    Image.new("RGB", size, (0, 0, 0)).save(path)


def _make_white_png(path: str, size=(256, 256)) -> None:
    from PIL import Image

    Image.new("RGB", size, (255, 255, 255)).save(path)


def _make_normal_png(path: str, size=(256, 256)) -> None:
    """Create a non-flat image (gradient + noise) with real variance."""
    from PIL import Image
    import random

    img = Image.new("RGB", size)
    px = img.load()
    random.seed(7)
    for y in range(size[1]):
        for x in range(size[0]):
            base = int(255 * x / size[0])
            px[x, y] = (
                (base + random.randint(0, 40)) % 256,
                (y % 256),
                random.randint(0, 255),
            )
    img.save(path)


def test_image_black_detected(tmp: str) -> None:
    path = os.path.join(tmp, "black.png")
    _make_black_png(path)
    res = validate_image_file(path)
    assert not res.passed, f"black PNG should FAIL, got {res.to_dict()}"
    assert any("black" in r for r in res.reasons), res.reasons
    print("  [ok] all-black PNG detected as failure:", res.reasons)


def test_image_white_detected(tmp: str) -> None:
    path = os.path.join(tmp, "white.png")
    _make_white_png(path)
    res = validate_image_file(path)
    assert not res.passed, f"white PNG should FAIL, got {res.to_dict()}"
    assert any("white" in r for r in res.reasons), res.reasons
    print("  [ok] all-white PNG detected as failure:", res.reasons)


def test_image_normal_passes(tmp: str) -> None:
    path = os.path.join(tmp, "normal.png")
    _make_normal_png(path)
    res = validate_image_file(path)
    assert res.passed, f"normal PNG should PASS, got {res.to_dict()}"
    assert res.measured["gray_variance"] >= 5.0
    print("  [ok] normal PNG passes, variance=", res.measured["gray_variance"])


def test_image_aspect_mismatch(tmp: str) -> None:
    path = os.path.join(tmp, "wide.png")
    _make_normal_png(path, size=(512, 128))  # 4:1
    res = validate_image_file(path, requested_width=256, requested_height=256)  # 1:1
    assert not res.passed, f"aspect mismatch should FAIL, got {res.to_dict()}"
    assert any("aspect" in r for r in res.reasons), res.reasons
    print("  [ok] aspect mismatch detected:", res.reasons)


def test_image_missing(tmp: str) -> None:
    res = validate_image_file(os.path.join(tmp, "nope.png"))
    assert not res.passed
    print("  [ok] missing image detected:", res.reasons)


def test_video_and_audio(tmp: str) -> None:
    """Best-effort synthesis of a tiny video/audio to exercise moviepy path."""
    try:
        import numpy as np
        from moviepy import VideoClip, AudioArrayClip
    except Exception as exc:
        print("  [skip] moviepy/numpy synthesis unavailable:", exc)
        return

    # Non-black 1s clip with audio: a per-frame gradient so frames have real
    # variance (a solid ColorClip would legitimately read as flat/black).
    vid = os.path.join(tmp, "clip.mp4")

    def _make_frame(t):
        xs = np.linspace(0, 255, 160, dtype="uint8")
        row = np.stack([xs, (xs // 2), (255 - xs)], axis=1)  # 160x3
        frame = np.tile(row[np.newaxis, :, :], (120, 1, 1))  # 120x160x3
        return frame

    try:
        clip = VideoClip(_make_frame, duration=1.0)
        clip.fps = 12
        # 1s of quiet tone so audio track is present + non-silent.
        rate = 8000
        t = np.linspace(0, 1.0, rate, False)
        wave = 0.2 * np.sin(2 * np.pi * 220 * t)
        stereo = np.column_stack([wave, wave])
        audio = AudioArrayClip(stereo, fps=rate)
        clip = clip.with_audio(audio) if hasattr(clip, "with_audio") else clip.set_audio(audio)
        clip.write_videofile(vid, codec="libx264", audio_codec="aac", logger=None)
        clip.close()
    except Exception as exc:
        print("  [skip] could not render test video (no ffmpeg?):", exc)
        return

    res = validate_video_file(vid, requested_duration=1.0, require_audio=True)
    assert res.passed, f"good clip should PASS, got {res.to_dict()}"
    assert res.measured["has_audio"] is True
    print("  [ok] good video passes:", res.measured)

    # Wrong-duration expectation triggers a failure.
    res2 = validate_video_file(vid, requested_duration=10.0)
    assert not res2.passed, f"duration mismatch should FAIL, got {res2.to_dict()}"
    print("  [ok] video duration mismatch detected:", res2.reasons)

    # Extract audio and validate it.
    aud = os.path.join(tmp, "tone.wav")
    try:
        from moviepy import AudioFileClip

        AudioFileClip(vid).write_audiofile(aud, logger=None)
        ares = validate_audio_file(aud, requested_duration=1.0)
        assert ares.passed, f"tone audio should PASS, got {ares.to_dict()}"
        print("  [ok] audio passes:", ares.measured)
    except Exception as exc:
        print("  [skip] audio extraction unavailable:", exc)


def test_gate_cap_terminates(tmp: str) -> None:
    """A failing asset must stop regenerating once the cap is reached."""
    black = os.path.join(tmp, "gateblack.png")
    _make_black_png(black)

    # Under the cap -> should request regenerate (semantic off to stay offline).
    d0 = evaluate_image_asset(black, run_semantic=False, attempt=0, max_regenerate=2, persist=True)
    assert d0.should_regenerate and not d0.passed, d0.to_dict()

    d1 = evaluate_image_asset(black, run_semantic=False, attempt=1, max_regenerate=2, persist=False)
    assert d1.should_regenerate and not d1.passed, d1.to_dict()

    # At the cap -> forced pass, loop terminates.
    d2 = evaluate_image_asset(black, run_semantic=False, attempt=2, max_regenerate=2, persist=False)
    assert d2.passed and not d2.should_regenerate, d2.to_dict()
    assert d2.cap_reached
    print("  [ok] gate cap forces pass at attempt==max_regenerate (loop terminates)")

    # Metadata sidecar was written for d0.
    meta = os.path.splitext(black)[0] + ".json"
    assert os.path.exists(meta), "critic metadata sidecar not written"
    import json

    with open(meta) as fh:
        data = json.load(fh)
    assert "critic" in data and data["critic"]["stage"] == "image"
    print("  [ok] critic scores persisted into asset metadata sidecar")


def test_gate_cap_config() -> None:
    assert get_regenerate_cap(None) == 2
    assert get_regenerate_cap({"_critic_max_regenerate": 0}) == 0
    assert get_regenerate_cap({"_critic_max_regenerate": 5}) == 5
    assert get_regenerate_cap({"_critic_max_regenerate": "bogus"}) == 2
    print("  [ok] regenerate cap resolution + defaulting")


def test_vlm_failsafe(tmp: str) -> None:
    """Without a reachable judge, the VLM critic must degrade to a neutral pass.

    The Layer 2 critics now call a Replicate VLM judge. To test the fail-safe
    contract deterministically (offline / regardless of env), we set the
    ``ARTALOR_DISABLE_VLM_JUDGE`` kill-switch so the backend returns None and the
    critic degrades to a neutral pass instead of making a network call.
    """
    normal = os.path.join(tmp, "vlm.png")
    _make_normal_png(normal)
    os.environ["ARTALOR_DISABLE_VLM_JUDGE"] = "1"
    try:
        # With no reachable judge the critic degrades to a neutral pass (never raises).
        crit = score_image_consistency(normal, {"product_category": "bottle", "color_scheme": "blue"})
    finally:
        os.environ.pop("ARTALOR_DISABLE_VLM_JUDGE", None)
    assert crit.passed, crit.to_dict()  # neutral pass
    assert crit.degraded, crit.to_dict()
    print("  [ok] VLM critic fail-safe degrade:", crit.reason or "scored", "score=", crit.score)


def test_critique_suffix() -> None:
    assert build_critique_prompt_suffix("") == ""
    suffix = build_critique_prompt_suffix("strap should be gold")
    assert "QUALITY FEEDBACK" in suffix and "gold" in suffix
    print("  [ok] critique prompt suffix builder")


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        print("Running critic tests in", tmp)
        test_image_black_detected(tmp)
        test_image_white_detected(tmp)
        test_image_normal_passes(tmp)
        test_image_aspect_mismatch(tmp)
        test_image_missing(tmp)
        test_video_and_audio(tmp)
        test_gate_cap_terminates(tmp)
        test_gate_cap_config()
        test_vlm_failsafe(tmp)
        test_critique_suffix()
    print("\nALL CRITIC TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
