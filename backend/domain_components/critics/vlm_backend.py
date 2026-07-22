# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Replicate VLM judge backend for the Layer 2 semantic critics.

The Layer 2 critics (:mod:`domain_components.critics.vlm_critic`) previously used
an OpenAI multimodal chat model with LangChain ``with_structured_output``. This
module replaces that with a proper open **VLM judge served on Replicate**
(default ``lucataco/qwen3-vl-8b-instruct``), which:

- accepts an ``media`` input that is a data URI *or* URL of an **image OR video**
  file — the model natively samples video frames itself (via ``video_fps``), so
  the same judge handles both images and video clips;
- returns a **plain string** (there is no structured-output mode). We therefore
  instruct the model to answer in a strict, parseable format
  (``SCORE: <0-1>`` on the first line + a short reason + an optional
  ``CRITIQUE:`` line) and parse that from the free text robustly with regex.

All network work is delegated to W1's reliability layer
(:func:`modules.tools.reliability.run_replicate_prediction`), which already does
create + bounded polling + retry + circuit breaking and returns the model output
or ``None`` on failure — this module intentionally writes **no** new poll loop.

Robustness contract: **import-safe and fail-safe.** Nothing here touches the
network / filesystem at import time, and :func:`judge_media` returns ``None`` on
any failure so callers degrade to a neutral pass.
"""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import os
import re
import sys
from dataclasses import dataclass
from typing import Any, Dict, Optional

logger = logging.getLogger("artalor.critics.vlm_backend")


# ---------------------------------------------------------------------------
# Verified defaults (safety net baked in, per the task's verified model facts).
# These are used whenever the config file is missing / unreadable / incomplete,
# so a broken config can never silently disable judging.
# ---------------------------------------------------------------------------

DEFAULT_MODEL: str = "lucataco/qwen3-vl-8b-instruct"
DEFAULT_VERSION: str = "39e893666996acf464cff75688ad49ac95ef54e9f1c688fbc677330acc478e11"
DEFAULT_FALLBACK_MODEL: str = "lucataco/qwen2-vl-7b-instruct"
DEFAULT_FALLBACK_VERSION: Optional[str] = None

# Economical generation defaults: deterministic + short answers, one call/asset.
DEFAULT_TEMPERATURE: float = 0.0
DEFAULT_TOP_P: float = 0.9
DEFAULT_MAX_NEW_TOKENS: int = 200
DEFAULT_VIDEO_FPS: float = 1.0

# Cap the wall-clock we will wait for a single judge call. A judge must never
# block the (already generation-bound) workflow for long.
DEFAULT_MAX_WAIT: float = 180.0


@dataclass
class VlmJudgeConfig:
    """Resolved configuration for the Replicate VLM judge.

    Attributes:
        model: Primary Replicate model id (e.g. ``lucataco/qwen3-vl-8b-instruct``).
        version: Pinned model version hash (appended as ``model:version`` when
            present so runs are reproducible), or ``None`` to use the latest.
        fallback_model: Model id tried when the primary judge is unreachable.
        fallback_version: Version hash for the fallback model, or ``None``.
        temperature / top_p / max_new_tokens: Generation controls (kept small /
            deterministic for economical judging).
        video_fps: Frames/sec Qwen3-VL samples from a video input.
        video_max_pixels: Optional per-frame pixel cap (``None`` -> model default).
    """

    model: str = DEFAULT_MODEL
    version: Optional[str] = DEFAULT_VERSION
    fallback_model: Optional[str] = DEFAULT_FALLBACK_MODEL
    fallback_version: Optional[str] = DEFAULT_FALLBACK_VERSION
    temperature: float = DEFAULT_TEMPERATURE
    top_p: float = DEFAULT_TOP_P
    max_new_tokens: int = DEFAULT_MAX_NEW_TOKENS
    video_fps: float = DEFAULT_VIDEO_FPS
    video_max_pixels: Optional[int] = None

    def model_ref(self) -> str:
        """Return the primary ``model`` or ``model:version`` reference string."""
        return f"{self.model}:{self.version}" if self.version else self.model

    def fallback_ref(self) -> Optional[str]:
        """Return the fallback ``model`` / ``model:version`` reference, if any."""
        if not self.fallback_model:
            return None
        if self.fallback_version:
            return f"{self.fallback_model}:{self.fallback_version}"
        return self.fallback_model


# ---------------------------------------------------------------------------
# Config loading (import-safe, cached, fail-safe to baked-in defaults)
# ---------------------------------------------------------------------------

_CONFIG_CACHE: Optional[VlmJudgeConfig] = None


def _candidate_config_paths() -> list:
    """Return candidate absolute paths for ``vlm_judge_config.json``.

    Looks next to this package (``backend/config``) and under ``$CWD/config`` so
    it resolves whether the server runs from ``backend/`` or the repo root.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    backend_root = os.path.abspath(os.path.join(here, "..", ".."))
    return [
        os.path.join(backend_root, "config", "vlm_judge_config.json"),
        os.path.join(os.getcwd(), "config", "vlm_judge_config.json"),
    ]


def load_judge_config(force_reload: bool = False) -> VlmJudgeConfig:
    """Load the VLM-judge config, falling back safely to verified defaults.

    Reads ``config/vlm_judge_config.json`` (``critic.vlm`` block) if present and
    merges it over the baked-in :class:`VlmJudgeConfig` defaults. Any missing key
    or unreadable file leaves the corresponding verified default in place, so
    judging is never disabled by a bad config. Result is cached.

    Args:
        force_reload: Re-read the file even if a cached config exists.

    Returns:
        A fully-populated :class:`VlmJudgeConfig` (never raises).
    """
    global _CONFIG_CACHE
    if _CONFIG_CACHE is not None and not force_reload:
        return _CONFIG_CACHE

    cfg = VlmJudgeConfig()
    raw: Dict[str, Any] = {}
    for path in _candidate_config_paths():
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as handle:
                    loaded = json.load(handle)
                if isinstance(loaded, dict):
                    raw = loaded
                    break
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("vlm_backend: could not read %s: %s", path, exc)

    try:
        vlm = ((raw.get("critic") or {}).get("vlm")) or {}
        if isinstance(vlm, dict):
            cfg.model = vlm.get("model") or cfg.model
            # ``version`` may legitimately be null -> keep the baked-in default
            # only when the key is entirely absent.
            if "version" in vlm:
                cfg.version = vlm.get("version") or None
            cfg.fallback_model = vlm.get("fallback_model", cfg.fallback_model)
            if "fallback_version" in vlm:
                cfg.fallback_version = vlm.get("fallback_version") or None

            params = vlm.get("parameters") or {}
            if isinstance(params, dict):
                cfg.temperature = _as_float(params.get("temperature"), cfg.temperature)
                cfg.top_p = _as_float(params.get("top_p"), cfg.top_p)
                cfg.max_new_tokens = _as_int(params.get("max_new_tokens"), cfg.max_new_tokens)
                cfg.video_fps = _as_float(params.get("video_fps"), cfg.video_fps)
                mp = params.get("video_max_pixels")
                cfg.video_max_pixels = _as_int(mp, None) if mp is not None else None
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("vlm_backend: malformed config, using defaults: %s", exc)
        cfg = VlmJudgeConfig()

    _CONFIG_CACHE = cfg
    return cfg


def _as_float(value: Any, default: Optional[float]) -> Optional[float]:
    """Coerce ``value`` to float, returning ``default`` on failure."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: Optional[int]) -> Optional[int]:
    """Coerce ``value`` to int, returning ``default`` on failure."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Media encoding
# ---------------------------------------------------------------------------

# Guard so we do not embed an absurdly large file as a base64 data URI. Videos
# above this are passed by whatever the caller gives (a URL) rather than inlined.
_MAX_INLINE_BYTES: int = 24 * 1024 * 1024  # 24 MiB


def media_to_data_uri(media_path: str) -> Optional[str]:
    """Encode a local image/video file as a base64 ``data:`` URI.

    Mirrors the historical ``_image_to_data_uri`` helper but also handles video
    mime types. Returns ``None`` when the file is missing, too large to inline,
    or unreadable.

    Args:
        media_path: Path to a local image or video file.

    Returns:
        A ``data:<mime>;base64,<...>`` string, or ``None`` on any failure.
    """
    try:
        if not media_path or not os.path.exists(media_path):
            return None
        size = os.path.getsize(media_path)
        if size > _MAX_INLINE_BYTES:
            logger.warning(
                "vlm_backend: media %s is %d bytes (> %d), too large to inline",
                media_path, size, _MAX_INLINE_BYTES,
            )
            return None
        mime, _ = mimetypes.guess_type(media_path)
        if mime is None:
            # Best-effort default by extension bucket.
            ext = os.path.splitext(media_path)[1].lower()
            mime = "video/mp4" if ext in (".mp4", ".mov", ".webm", ".mkv") else "image/png"
        with open(media_path, "rb") as handle:
            b64 = base64.b64encode(handle.read()).decode("utf-8")
        return f"data:{mime};base64,{b64}"
    except Exception as exc:
        logger.warning("vlm_backend: failed to encode media %s: %s", media_path, exc)
        return None


def _resolve_media_input(media_path_or_uri: str) -> Optional[str]:
    """Resolve the ``media`` input value for the model.

    - A ``data:`` URI or an ``http(s)://`` URL is passed through unchanged.
    - A local file path is base64-encoded into a data URI.

    Returns ``None`` when a local path cannot be encoded.
    """
    if not media_path_or_uri:
        return None
    lower = media_path_or_uri.lower()
    if lower.startswith("data:") or lower.startswith("http://") or lower.startswith("https://"):
        return media_path_or_uri
    return media_to_data_uri(media_path_or_uri)


# ---------------------------------------------------------------------------
# Environment / SDK bootstrap
# ---------------------------------------------------------------------------

def _ensure_backend_on_path() -> None:
    """Add ``backend/`` to ``sys.path`` so ``modules.*`` imports resolve.

    Import-safe: only mutates ``sys.path`` (no side effects), matching the
    pattern the existing critics use.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    backend_root = os.path.abspath(os.path.join(here, "..", ".."))
    if backend_root not in sys.path:
        sys.path.append(backend_root)


def _replicate_token_present() -> bool:
    """Whether a Replicate token is available in the environment.

    Best-effort: attempts to load it from the project-root ``.token`` file (the
    same convention the server / ``run_test.sh`` use) if it is not already in the
    environment. Never raises.
    """
    if os.getenv("REPLICATE_API_TOKEN"):
        return True
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        # backend/domain_components/critics -> repo root is three levels up.
        repo_root = os.path.abspath(os.path.join(here, "..", "..", ".."))
        token_path = os.path.join(repo_root, ".token")
        if os.path.exists(token_path):
            with open(token_path, "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if line.startswith("replicate_api="):
                        value = line.split("=", 1)[1].strip()
                        if value:
                            os.environ.setdefault("REPLICATE_API_TOKEN", value)
                            return True
    except Exception:  # pragma: no cover - defensive
        pass
    return bool(os.getenv("REPLICATE_API_TOKEN"))


# ---------------------------------------------------------------------------
# Output normalization + score parsing
# ---------------------------------------------------------------------------

def normalize_output(output: Any) -> str:
    """Normalize a Replicate ``output`` into a single text string.

    Qwen3-VL returns a plain string, but Replicate may deliver it as a list of
    string chunks (streamed tokens) depending on the SDK path. This joins any
    such structure into one string and strips surrounding whitespace.
    """
    if output is None:
        return ""
    if isinstance(output, str):
        return output.strip()
    if isinstance(output, (list, tuple)):
        parts = [p for p in output if isinstance(p, str)]
        return "".join(parts).strip()
    # Some SDKs yield an iterator of chunks.
    try:
        return "".join(str(p) for p in output).strip()
    except Exception:
        return str(output).strip()


# Matches ``SCORE: 0.83`` / ``score = 0.5`` / ``Score - .7`` etc. (case-insensitive).
_SCORE_RE = re.compile(r"score\s*[:=\-]?\s*([01](?:\.\d+)?|\.\d+|\d+(?:\.\d+)?)", re.IGNORECASE)
# Fallback: an ``x/10`` or percentage style rating anywhere in the text.
_OUT_OF_TEN_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*/\s*10\b")
_PERCENT_RE = re.compile(r"\b(\d{1,3}(?:\.\d+)?)\s*%")
_CRITIQUE_RE = re.compile(r"critique\s*[:\-]\s*(.+)", re.IGNORECASE | re.DOTALL)
_REASON_RE = re.compile(r"reason\s*[:\-]\s*(.+)", re.IGNORECASE)


def parse_score(text: str) -> Optional[float]:
    """Extract a ``[0.0, 1.0]`` quality score from the VLM's free-text answer.

    Robust parsing order:
    1. an explicit ``SCORE: <n>`` field (the format we ask for);
    2. an ``<n>/10`` rating (normalized by /10);
    3. an ``<n>%`` rating (normalized by /100);
    4. otherwise ``None`` (caller degrades to a neutral pass).

    Any value found is clamped into ``[0.0, 1.0]``.

    Args:
        text: The raw / normalized model output string.

    Returns:
        A float in ``[0.0, 1.0]``, or ``None`` when nothing parseable is found.
    """
    if not text:
        return None

    match = _SCORE_RE.search(text)
    if match:
        val = _to_float(match.group(1))
        if val is not None:
            # The instruction asks for a 0-1 score. If the model wrote a larger
            # number, infer the scale it likely used: a value in (1, 2) is almost
            # certainly a 0-1 score that overshot slightly -> clamp; [2, 10] is a
            # 0-10 rating -> /10; (10, 100] is a percentage -> /100.
            if val > 100.0:
                val = val / 100.0
            elif val > 10.0:
                val = val / 100.0
            elif val >= 2.0:
                val = val / 10.0
            return _clamp01(val)

    ten = _OUT_OF_TEN_RE.search(text)
    if ten:
        val = _to_float(ten.group(1))
        if val is not None:
            return _clamp01(val / 10.0)

    pct = _PERCENT_RE.search(text)
    if pct:
        val = _to_float(pct.group(1))
        if val is not None:
            return _clamp01(val / 100.0)

    return None


def parse_critique(text: str) -> str:
    """Extract the actionable critique fragment from the VLM's answer.

    Prefers an explicit ``CRITIQUE:`` line; falls back to a ``REASON:`` line.
    Returns an empty string when neither is present.
    """
    if not text:
        return ""
    match = _CRITIQUE_RE.search(text)
    if match:
        return _first_paragraph(match.group(1))
    match = _REASON_RE.search(text)
    if match:
        return _first_paragraph(match.group(1))
    return ""


def parse_reason(text: str) -> str:
    """Extract a short reason/justification for the score.

    Prefers a ``REASON:`` line; otherwise returns a trimmed one-line summary of
    the answer with the ``SCORE:`` prefix removed.
    """
    if not text:
        return ""
    match = _REASON_RE.search(text)
    if match:
        return _first_paragraph(match.group(1))
    # Strip a leading SCORE line and use the remaining first non-empty line.
    stripped = _SCORE_RE.sub("", text, count=1).strip()
    for line in stripped.splitlines():
        line = line.strip(" -•\t")
        if line:
            return line[:400]
    return stripped[:400]


def _first_paragraph(text: str) -> str:
    """Trim to the first meaningful chunk (up to ~400 chars, first blank line)."""
    text = (text or "").strip()
    if not text:
        return ""
    # Cut at the first blank line if the model wrote multiple sections.
    parts = re.split(r"\n\s*\n", text, maxsplit=1)
    return parts[0].strip()[:400]


def _to_float(value: Any) -> Optional[float]:
    """Parse a float, returning ``None`` on failure."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clamp01(value: float) -> float:
    """Clamp a float into ``[0.0, 1.0]``."""
    return max(0.0, min(1.0, value))


# ---------------------------------------------------------------------------
# Public backend entry point
# ---------------------------------------------------------------------------

def judge_media(
    media_path_or_uri: Optional[str],
    instruction: str,
    *,
    is_video: bool = False,
    model: Optional[str] = None,
    version: Optional[str] = None,
    fps: Optional[float] = None,
    max_wait: Optional[float] = None,
    should_abort=None,
) -> Optional[str]:
    """Judge an image or video with the Replicate VLM and return its raw answer.

    Encodes a local image/video as a data URI (or passes a URL / data URI
    through), builds the model inputs (``media`` + ``prompt`` + economical
    generation controls, plus ``video_fps`` / ``video_max_pixels`` for video),
    and runs the prediction via W1's
    :func:`modules.tools.reliability.run_replicate_prediction` — **no new poll
    loop**. On any failure (missing token, missing/oversized media, provider
    error, circuit open) it returns ``None`` so callers degrade to a neutral
    pass. If the primary model fails and a fallback is configured, the fallback
    is tried once.

    Args:
        media_path_or_uri: Local path, ``data:`` URI, or ``http(s)`` URL of the
            image/video to judge.
        instruction: The instruction/prompt text sent as the model ``prompt``.
        is_video: ``True`` if the media is a video (adds ``video_fps`` sampling).
        model: Override the configured primary model id (``model`` or
            ``model:version``); defaults to config.
        version: Override the configured version hash for ``model``.
        fps: Override the configured ``video_fps`` (video only).
        max_wait: Hard wall-clock cap for the judge call (seconds).
        should_abort: Optional cooperative-stop predicate forwarded to the
            reliability layer.

    Returns:
        The raw model output as a normalized string, or ``None`` on any failure.
    """
    if not media_path_or_uri or not instruction:
        return None

    # Explicit kill-switch: operators (or offline tests) can hard-disable the
    # VLM judge so every critic degrades to a neutral pass without any network.
    if os.getenv("ARTALOR_DISABLE_VLM_JUDGE"):
        logger.info("vlm_backend.judge_media: disabled via ARTALOR_DISABLE_VLM_JUDGE")
        return None

    if not _replicate_token_present():
        logger.warning("vlm_backend.judge_media: no REPLICATE_API_TOKEN (fail-safe None)")
        return None

    media_value = _resolve_media_input(media_path_or_uri)
    if media_value is None:
        logger.warning("vlm_backend.judge_media: could not resolve media input (fail-safe None)")
        return None

    cfg = load_judge_config()

    inputs: Dict[str, Any] = {
        "media": media_value,
        "prompt": instruction,
        "temperature": cfg.temperature,
        "top_p": cfg.top_p,
        "max_new_tokens": cfg.max_new_tokens,
    }
    if is_video:
        inputs["video_fps"] = float(fps) if fps is not None else cfg.video_fps
        if cfg.video_max_pixels is not None:
            inputs["video_max_pixels"] = cfg.video_max_pixels

    wait = max_wait if max_wait is not None else DEFAULT_MAX_WAIT

    # Build the ordered list of model references to try (primary, then fallback).
    refs = []
    if model:
        refs.append(f"{model}:{version}" if version else model)
    else:
        refs.append(cfg.model_ref())
    fb = cfg.fallback_ref()
    if fb and fb not in refs:
        refs.append(fb)

    _ensure_backend_on_path()
    try:
        from modules.tools.reliability import run_replicate_prediction
        from modules.infra import CircuitOpenError
    except Exception as exc:  # pragma: no cover - env dependent
        logger.warning("vlm_backend.judge_media: reliability layer unavailable: %s", exc)
        return None

    last_err: Optional[Exception] = None
    for ref in refs:
        try:
            output = run_replicate_prediction(
                ref,
                inputs,
                label="vlm_judge",
                should_abort=should_abort,
                max_wait=wait,
            )
        except CircuitOpenError as exc:
            logger.warning("vlm_backend.judge_media: circuit open for %s: %s", ref, exc)
            last_err = exc
            continue
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("vlm_backend.judge_media: call failed for %s: %s", ref, exc)
            last_err = exc
            continue

        text = normalize_output(output)
        if text:
            return text
        logger.warning("vlm_backend.judge_media: empty output from %s", ref)

    if last_err is not None:
        logger.warning("vlm_backend.judge_media: all judge models failed: %s", last_err)
    return None
