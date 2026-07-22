# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Layer 1 — deterministic, no-LLM asset validators.

After an asset is generated the workflow *reads it back from disk* and validates
that it is a real, non-corrupt file matching what was requested. These checks are
cheap (PIL / moviepy only), deterministic and run before any expensive VLM call.

All validators return a :class:`ValidationResult` and never raise: an unreadable
or missing file yields ``passed=False`` with a reason, while an *unexpected*
internal error degrades to ``passed=True`` (fail-safe) with a warning reason, so
a bug in a validator can never block video creation.

Public functions:
- :func:`validate_image_file`
- :func:`validate_video_file`
- :func:`validate_audio_file`
"""

from __future__ import annotations

import os
import math
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("artalor.critics.deterministic")


@dataclass
class ValidationResult:
    """Structured result of a deterministic asset validation.

    Attributes:
        asset_type: One of ``"image"`` / ``"video"`` / ``"audio"``.
        passed: ``True`` if the asset meets the deterministic quality bar.
        reasons: Human-readable failure/warning reasons (empty when clean).
        measured: Measured values (resolution, duration, variance, ...), useful
            for debugging and for persisting into asset metadata.
        checked: ``True`` if the check actually ran (``False`` when skipped, e.g.
            missing optional dependency). A skipped check is treated as a pass.
    """

    asset_type: str
    passed: bool = True
    reasons: List[str] = field(default_factory=list)
    measured: Dict[str, Any] = field(default_factory=dict)
    checked: bool = True

    def fail(self, reason: str) -> "ValidationResult":
        """Record a failure reason and mark the result as not passed."""
        self.passed = False
        self.reasons.append(reason)
        return self

    def warn(self, reason: str) -> "ValidationResult":
        """Record a non-fatal warning reason without changing pass state."""
        self.reasons.append(reason)
        return self

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to a plain dict for JSON metadata persistence."""
        return {
            "asset_type": self.asset_type,
            "passed": self.passed,
            "reasons": list(self.reasons),
            "measured": dict(self.measured),
            "checked": self.checked,
        }


# ---------------------------------------------------------------------------
# Image
# ---------------------------------------------------------------------------

def validate_image_file(
    image_path: Optional[str],
    requested_width: Optional[int] = None,
    requested_height: Optional[int] = None,
    requested_aspect: Optional[float] = None,
    aspect_tolerance: float = 0.15,
    min_variance: float = 5.0,
) -> ValidationResult:
    """Validate a generated image file on disk.

    Checks performed:
    - file exists and is a non-empty, PIL-decodable image;
    - real resolution / aspect ratio vs. requested (if provided);
    - not effectively all-black / all-white / flat (grayscale histogram
      variance below ``min_variance`` is treated as a blank/corrupt frame).

    Args:
        image_path: Path to the generated image (``None`` -> fail: missing).
        requested_width: Expected width in px, if known.
        requested_height: Expected height in px, if known.
        requested_aspect: Expected aspect ratio (w/h). If omitted but width and
            height are given, it is derived from them.
        aspect_tolerance: Allowed relative deviation of measured vs requested
            aspect ratio (0.15 == 15%).
        min_variance: Minimum grayscale pixel variance below which the image is
            considered blank/flat (all-black, all-white or a solid fill).

    Returns:
        A :class:`ValidationResult` with ``asset_type == "image"``.
    """
    result = ValidationResult(asset_type="image")

    if not image_path or not isinstance(image_path, str):
        return result.fail("image path is empty/None")
    if not os.path.exists(image_path):
        return result.fail(f"image file does not exist: {os.path.basename(image_path)}")
    try:
        if os.path.getsize(image_path) == 0:
            return result.fail("image file is 0 bytes")
    except OSError as exc:  # pragma: no cover - filesystem edge
        return result.fail(f"cannot stat image file: {exc}")

    try:
        from PIL import Image, ImageStat
    except Exception as exc:  # pragma: no cover - PIL always present per env
        logger.warning("PIL unavailable, skipping image validation: %s", exc)
        result.checked = False
        return result.warn("PIL unavailable; validation skipped (fail-safe pass)")

    try:
        with Image.open(image_path) as img:
            img.verify()  # detect truncated/corrupt files
        # verify() leaves the image unusable; reopen for measurements.
        with Image.open(image_path) as img:
            width, height = img.size
            result.measured["width"] = width
            result.measured["height"] = height
            result.measured["mode"] = img.mode

            if width <= 0 or height <= 0:
                return result.fail("image has non-positive dimensions")

            # Blank / flat detection via grayscale variance.
            gray = img.convert("L")
            stat = ImageStat.Stat(gray)
            mean = stat.mean[0] if stat.mean else 0.0
            variance = (stat.stddev[0] ** 2) if stat.stddev else 0.0
            result.measured["gray_mean"] = round(mean, 3)
            result.measured["gray_variance"] = round(variance, 3)

            if variance < min_variance:
                if mean <= 16:
                    result.fail(f"image is effectively all-black (variance={variance:.2f})")
                elif mean >= 239:
                    result.fail(f"image is effectively all-white (variance={variance:.2f})")
                else:
                    result.fail(f"image is flat/blank (variance={variance:.2f} < {min_variance})")

        # Resolution / aspect checks.
        _check_aspect(
            result,
            width,
            height,
            requested_width,
            requested_height,
            requested_aspect,
            aspect_tolerance,
        )
        return result
    except Exception as exc:
        # Corrupt/undecodable is a genuine failure (not a critic bug).
        return result.fail(f"image is corrupt/undecodable: {exc}")


def _check_aspect(
    result: ValidationResult,
    width: int,
    height: int,
    requested_width: Optional[int],
    requested_height: Optional[int],
    requested_aspect: Optional[float],
    aspect_tolerance: float,
) -> None:
    """Compare measured aspect ratio against the requested one (in place)."""
    target_aspect = requested_aspect
    if target_aspect is None and requested_width and requested_height:
        target_aspect = requested_width / float(requested_height)
    if target_aspect is None or target_aspect <= 0 or height <= 0:
        return
    measured_aspect = width / float(height)
    result.measured["aspect"] = round(measured_aspect, 4)
    result.measured["requested_aspect"] = round(target_aspect, 4)
    rel_dev = abs(measured_aspect - target_aspect) / target_aspect
    if rel_dev > aspect_tolerance:
        result.fail(
            f"aspect ratio {measured_aspect:.3f} deviates {rel_dev*100:.0f}% from "
            f"requested {target_aspect:.3f} (tol {aspect_tolerance*100:.0f}%)"
        )


# ---------------------------------------------------------------------------
# Video
# ---------------------------------------------------------------------------

def validate_video_file(
    video_path: Optional[str],
    requested_duration: Optional[float] = None,
    duration_tolerance: float = 0.35,
    require_audio: bool = False,
    min_first_frame_variance: float = 5.0,
    min_duration: float = 0.2,
) -> ValidationResult:
    """Validate a generated video file on disk.

    Checks performed:
    - file exists and is non-empty and openable by moviepy;
    - duration is plausible (> ``min_duration``) and, if a target is given, within
      ``duration_tolerance`` of ``requested_duration``;
    - a positive frame count (fps * duration);
    - the first frame is not effectively black;
    - audio track presence (failure only when ``require_audio`` is ``True``,
      otherwise recorded as a measured flag + warning).

    Args:
        video_path: Path to the generated video (``None`` -> fail: missing).
        requested_duration: Expected clip duration in seconds, if known.
        duration_tolerance: Allowed relative deviation of measured vs requested
            duration.
        require_audio: If ``True``, a missing audio track is a failure.
        min_first_frame_variance: Minimum grayscale variance of the first frame
            below which it is considered a black/blank frame.
        min_duration: Minimum plausible duration in seconds.

    Returns:
        A :class:`ValidationResult` with ``asset_type == "video"``.
    """
    result = ValidationResult(asset_type="video")

    if not video_path or not isinstance(video_path, str):
        return result.fail("video path is empty/None")
    if not os.path.exists(video_path):
        return result.fail(f"video file does not exist: {os.path.basename(video_path)}")
    try:
        if os.path.getsize(video_path) == 0:
            return result.fail("video file is 0 bytes")
    except OSError as exc:  # pragma: no cover
        return result.fail(f"cannot stat video file: {exc}")

    try:
        from moviepy import VideoFileClip
    except Exception as exc:  # pragma: no cover - moviepy present per env
        logger.warning("moviepy unavailable, skipping video validation: %s", exc)
        result.checked = False
        return result.warn("moviepy unavailable; validation skipped (fail-safe pass)")

    clip = None
    try:
        clip = VideoFileClip(video_path)
        duration = float(clip.duration) if clip.duration else 0.0
        fps = float(clip.fps) if getattr(clip, "fps", None) else 0.0
        has_audio = clip.audio is not None
        result.measured["duration"] = round(duration, 3)
        result.measured["fps"] = round(fps, 3)
        result.measured["frame_count"] = int(round(fps * duration)) if fps and duration else 0
        result.measured["has_audio"] = has_audio
        try:
            result.measured["width"], result.measured["height"] = clip.size
        except Exception:
            pass

        if duration <= min_duration:
            result.fail(f"video duration {duration:.2f}s is implausibly short (<= {min_duration}s)")
        elif requested_duration and requested_duration > 0:
            rel_dev = abs(duration - requested_duration) / requested_duration
            result.measured["duration_deviation"] = round(rel_dev, 3)
            if rel_dev > duration_tolerance:
                result.fail(
                    f"duration {duration:.2f}s deviates {rel_dev*100:.0f}% from "
                    f"requested {requested_duration:.2f}s (tol {duration_tolerance*100:.0f}%)"
                )

        if result.measured["frame_count"] <= 0:
            result.fail("video has no decodable frames (frame_count == 0)")

        # First-frame black detection.
        first_frame_variance = _first_frame_variance(clip)
        if first_frame_variance is not None:
            result.measured["first_frame_variance"] = round(first_frame_variance, 3)
            if first_frame_variance < min_first_frame_variance:
                result.fail(
                    f"first frame is effectively black/blank "
                    f"(variance={first_frame_variance:.2f} < {min_first_frame_variance})"
                )

        # Audio presence.
        if not has_audio:
            if require_audio:
                result.fail("video has no audio track")
            else:
                result.warn("video has no audio track (not required at this stage)")

        return result
    except Exception as exc:
        return result.fail(f"video is corrupt/unreadable: {exc}")
    finally:
        if clip is not None:
            try:
                clip.close()
            except Exception:  # pragma: no cover
                pass


def _first_frame_variance(clip) -> Optional[float]:
    """Return grayscale variance of the video's first frame, or ``None``.

    Uses a luminance approximation over RGB. Failures degrade to ``None`` so the
    caller simply skips the black-frame check.
    """
    try:
        frame = clip.get_frame(0.0)
    except Exception:  # pragma: no cover - decode edge
        return None
    try:
        # frame is HxWx3 (uint8). Compute variance of luminance without numpy
        # hard dependency, but numpy is pulled in by moviepy so use it if present.
        try:
            import numpy as np  # moviepy dependency

            arr = np.asarray(frame, dtype="float64")
            if arr.ndim == 3 and arr.shape[2] >= 3:
                lum = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
            else:
                lum = arr
            return float(lum.var())
        except Exception:
            # Pure-python fallback (sampled) if numpy unavailable.
            flat: List[float] = []
            rows = frame if hasattr(frame, "__iter__") else []
            for r_idx, row in enumerate(rows):
                if r_idx % 8:  # sample every 8th row for speed
                    continue
                for c_idx, px in enumerate(row):
                    if c_idx % 8:
                        continue
                    if hasattr(px, "__iter__"):
                        vals = list(px)
                        lum = 0.299 * vals[0] + 0.587 * vals[1] + 0.114 * vals[2] if len(vals) >= 3 else float(vals[0])
                    else:
                        lum = float(px)
                    flat.append(lum)
            if not flat:
                return None
            mean = sum(flat) / len(flat)
            return sum((v - mean) ** 2 for v in flat) / len(flat)
    except Exception:  # pragma: no cover
        return None


# ---------------------------------------------------------------------------
# Audio
# ---------------------------------------------------------------------------

def validate_audio_file(
    audio_path: Optional[str],
    requested_duration: Optional[float] = None,
    duration_tolerance: float = 0.5,
    min_duration: float = 0.15,
    silence_rms_threshold: float = 1e-4,
) -> ValidationResult:
    """Validate a generated audio (TTS/BGM) file on disk.

    Checks performed:
    - file exists, is non-empty and openable by moviepy;
    - duration is plausible (> ``min_duration``) and, if a target is given, within
      ``duration_tolerance`` of ``requested_duration``;
    - sample rate is recorded (and flagged if unreadable);
    - silence detection: mean RMS below ``silence_rms_threshold`` marks the clip
      as effectively silent (common TTS failure mode).

    Args:
        audio_path: Path to the generated audio file (``None`` -> fail: missing).
        requested_duration: Expected duration in seconds, if known.
        duration_tolerance: Allowed relative deviation of measured vs requested.
        min_duration: Minimum plausible duration in seconds.
        silence_rms_threshold: RMS amplitude below which audio is deemed silent
            (samples assumed normalized to roughly [-1, 1]).

    Returns:
        A :class:`ValidationResult` with ``asset_type == "audio"``.
    """
    result = ValidationResult(asset_type="audio")

    if not audio_path or not isinstance(audio_path, str):
        return result.fail("audio path is empty/None")
    if not os.path.exists(audio_path):
        return result.fail(f"audio file does not exist: {os.path.basename(audio_path)}")
    try:
        if os.path.getsize(audio_path) == 0:
            return result.fail("audio file is 0 bytes")
    except OSError as exc:  # pragma: no cover
        return result.fail(f"cannot stat audio file: {exc}")

    try:
        from moviepy import AudioFileClip
    except Exception as exc:  # pragma: no cover
        logger.warning("moviepy unavailable, skipping audio validation: %s", exc)
        result.checked = False
        return result.warn("moviepy unavailable; validation skipped (fail-safe pass)")

    clip = None
    try:
        clip = AudioFileClip(audio_path)
        duration = float(clip.duration) if clip.duration else 0.0
        fps = int(clip.fps) if getattr(clip, "fps", None) else 0
        result.measured["duration"] = round(duration, 3)
        result.measured["sample_rate"] = fps

        if duration <= min_duration:
            result.fail(f"audio duration {duration:.2f}s is implausibly short (<= {min_duration}s)")
        elif requested_duration and requested_duration > 0:
            rel_dev = abs(duration - requested_duration) / requested_duration
            result.measured["duration_deviation"] = round(rel_dev, 3)
            if rel_dev > duration_tolerance:
                result.warn(
                    f"audio duration {duration:.2f}s deviates {rel_dev*100:.0f}% from "
                    f"requested {requested_duration:.2f}s (tol {duration_tolerance*100:.0f}%)"
                )

        if fps <= 0:
            result.warn("audio sample rate unreadable")

        # Silence detection over a bounded sample of the waveform.
        rms = _audio_rms(clip, duration)
        if rms is not None:
            result.measured["rms"] = round(rms, 6)
            if rms < silence_rms_threshold:
                result.fail(f"audio is effectively silent (rms={rms:.2e} < {silence_rms_threshold:.0e})")

        return result
    except Exception as exc:
        return result.fail(f"audio is corrupt/unreadable: {exc}")
    finally:
        if clip is not None:
            try:
                clip.close()
            except Exception:  # pragma: no cover
                pass


def _audio_rms(clip, duration: float) -> Optional[float]:
    """Return the mean RMS amplitude of an audio clip, or ``None`` on failure.

    Reads the whole waveform (bounded — TTS/BGM clips are short) via moviepy's
    ``to_soundarray`` and computes RMS with numpy. Degrades to ``None`` if the
    waveform cannot be read.
    """
    if duration <= 0:
        return None
    try:
        import numpy as np

        arr = clip.to_soundarray(fps=8000)
        if arr is None or getattr(arr, "size", 0) == 0:
            return None
        arr = np.asarray(arr, dtype="float64")
        return float(math.sqrt(float((arr ** 2).mean())))
    except Exception:  # pragma: no cover - decode edge
        return None
