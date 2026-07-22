# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Layer 3 — quality gate + regenerate decision.

This layer combines the cheap deterministic validators (Layer 1) and the VLM
semantic critics (Layer 2) into a single decision for each asset:

- **pass** — the asset clears the quality bar, continue the workflow;
- **regenerate-with-critique** — quality is poor and we are still under the
  regenerate cap; a critique string is produced to augment the prompt on retry.

A config-driven **regenerate cap** (``DEFAULT_MAX_REGENERATE``, overridable via
:func:`get_regenerate_cap`) guarantees the feedback loop always terminates: once
the per-stage attempt counter reaches the cap, the gate forces ``pass`` so the
graph proceeds to the next node.

All scores + reasons are written back into the existing asset metadata JSON
(the ``{asset}.json`` sidecar produced by ``BaseNode.save_asset_metadata``) so
the frontend and later stages can display why an asset was accepted / retried.

The public functions here are pure/orchestration helpers designed to be called
from workflow critic nodes; they never raise (fail-safe: on error they return a
``pass`` decision).
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .deterministic_validators import (
    ValidationResult,
    validate_audio_file,
    validate_image_file,
    validate_video_file,
)
from .vlm_critic import (
    SemanticCritique,
    score_image_consistency,
    score_prompt_alignment,
    score_video_quality,
)

logger = logging.getLogger("artalor.critics.gate")

# Default maximum number of *regenerations* per critic stage. Small so any loop
# terminates well within the graph recursion_limit (50). Attempt 0 is the first
# generation; the gate allows up to this many extra attempts.
DEFAULT_MAX_REGENERATE: int = 2


@dataclass
class QualityDecision:
    """Combined quality decision for one asset (or one stage of assets).

    Attributes:
        stage: Which critic stage produced it (``"image"`` / ``"video"`` /
            ``"final"``).
        should_regenerate: ``True`` if the asset failed *and* we are under the
            regenerate cap.
        passed: ``True`` if the asset met the quality bar (or the cap forced a
            pass).
        attempt: The current attempt counter used for this decision.
        max_regenerate: The cap in force.
        critique: Aggregated actionable critique to augment prompts on retry
            (empty when passing).
        reasons: Flat list of all failure/warning reasons across layers.
        scores: Named scores that were computed (for metadata / UI).
        details: Per-item structured payloads (validator + critic dicts).
    """

    stage: str
    should_regenerate: bool = False
    passed: bool = True
    attempt: int = 0
    max_regenerate: int = DEFAULT_MAX_REGENERATE
    critique: str = ""
    reasons: List[str] = field(default_factory=list)
    scores: Dict[str, float] = field(default_factory=dict)
    details: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def cap_reached(self) -> bool:
        """Whether the regenerate cap has been reached (forces a pass)."""
        return self.attempt >= self.max_regenerate

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to a plain dict for JSON metadata persistence."""
        return {
            "stage": self.stage,
            "should_regenerate": self.should_regenerate,
            "passed": self.passed,
            "attempt": self.attempt,
            "max_regenerate": self.max_regenerate,
            "cap_reached": self.cap_reached,
            "critique": self.critique,
            "reasons": list(self.reasons),
            "scores": dict(self.scores),
        }


# ---------------------------------------------------------------------------
# Config / cap
# ---------------------------------------------------------------------------

def get_regenerate_cap(state: Optional[dict] = None, config_manager: Any = None) -> int:
    """Resolve the regenerate cap from state / config, defaulting safely.

    Resolution order (first hit wins):
    1. ``state['_critic_max_regenerate']`` (per-run override);
    2. ``config_manager.get_workflow_config()['critic']['max_regenerate']`` if the
       config manager exposes such a getter (best-effort, never required);
    3. :data:`DEFAULT_MAX_REGENERATE`.

    Args:
        state: The workflow state dict (may be ``None``).
        config_manager: Optional workflow config manager (W4-owned; only read).

    Returns:
        A non-negative integer cap. Always returns a sane value (never raises).
    """
    # 1. State override.
    if isinstance(state, dict):
        raw = state.get("_critic_max_regenerate")
        cap = _coerce_cap(raw)
        if cap is not None:
            return cap

    # 2. Config manager (best-effort, tolerant of any interface shape).
    if config_manager is not None:
        for getter in ("get_workflow_config", "get_config"):
            try:
                fn = getattr(config_manager, getter, None)
                if callable(fn):
                    cfg = fn()
                    if isinstance(cfg, dict):
                        critic_cfg = cfg.get("critic") or {}
                        cap = _coerce_cap(critic_cfg.get("max_regenerate"))
                        if cap is not None:
                            return cap
            except Exception:  # pragma: no cover - defensive
                continue

    return DEFAULT_MAX_REGENERATE


def _coerce_cap(raw: Any) -> Optional[int]:
    """Coerce an arbitrary value to a non-negative cap, or ``None`` if invalid."""
    try:
        cap = int(raw)
    except (TypeError, ValueError):
        return None
    return max(0, cap)


# ---------------------------------------------------------------------------
# Critique aggregation
# ---------------------------------------------------------------------------

def build_critique_prompt_suffix(critique: str) -> str:
    """Wrap a raw critique string as a prompt-augmentation suffix.

    The returned block is appended to the original prompt on regeneration so the
    generator gets targeted, actionable feedback. Returns ``""`` for empty input.
    """
    critique = (critique or "").strip()
    if not critique:
        return ""
    return (
        "\n\n[QUALITY FEEDBACK — previous attempt was rejected by the automatic "
        "critic. Fix the following on this regeneration]:\n" + critique
    )


def _persist_metadata(asset_path: Optional[str], payload: Dict[str, Any]) -> None:
    """Merge a ``critic`` payload into the asset's ``{asset}.json`` sidecar.

    Reuses the existing metadata convention (``BaseNode.save_asset_metadata``
    writes ``{base}.json`` next to the asset). We merge rather than overwrite so
    generation metadata (model, prompt, ...) is preserved. Fail-safe: any error
    is swallowed with a warning.
    """
    if not asset_path:
        return
    base, _ = os.path.splitext(asset_path)
    meta_path = f"{base}.json"
    try:
        existing: Dict[str, Any] = {}
        if os.path.exists(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as handle:
                    loaded = json.load(handle)
                    if isinstance(loaded, dict):
                        existing = loaded
            except Exception:
                existing = {}
        existing["critic"] = payload
        with open(meta_path, "w", encoding="utf-8") as handle:
            json.dump(existing, handle, indent=2, ensure_ascii=False)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("quality_gate: failed to persist critic metadata for %s: %s", asset_path, exc)


# ---------------------------------------------------------------------------
# Image stage
# ---------------------------------------------------------------------------

def evaluate_image_asset(
    image_path: Optional[str],
    *,
    storyboard_description: Optional[str] = None,
    product_description: Any = None,
    requested_width: Optional[int] = None,
    requested_height: Optional[int] = None,
    run_semantic: bool = True,
    attempt: int = 0,
    max_regenerate: int = DEFAULT_MAX_REGENERATE,
    persist: bool = True,
) -> QualityDecision:
    """Evaluate a single generated image and decide pass / regenerate.

    Runs Layer 1 (deterministic) always; Layer 2 (VLM consistency + alignment)
    only when Layer 1 passes and ``run_semantic`` is ``True`` — this keeps LLM
    usage economical (no VLM call on an obviously broken image). Writes the
    combined scores into the image's metadata sidecar.

    Args:
        image_path: Path to the generated image (typically the first frame).
        storyboard_description: The scene description this image should depict.
        product_description: Structured reference product description for the
            consistency critic.
        requested_width / requested_height: Requested resolution, if known.
        run_semantic: Whether to run the (LLM) semantic critics.
        attempt: Current regenerate attempt counter for the image stage.
        max_regenerate: Regenerate cap in force.
        persist: Whether to write scores into the asset metadata sidecar.

    Returns:
        A :class:`QualityDecision` (``stage == "image"``). Never raises.
    """
    decision = QualityDecision(stage="image", attempt=attempt, max_regenerate=max_regenerate)
    try:
        det: ValidationResult = validate_image_file(
            image_path,
            requested_width=requested_width,
            requested_height=requested_height,
        )
        decision.details.append({"validator": det.to_dict()})
        decision.reasons.extend(det.reasons)

        semantic_failed = False
        if det.passed and run_semantic:
            if product_description is not None:
                consistency = score_image_consistency(image_path, product_description)
                decision.details.append({"consistency": consistency.to_dict()})
                decision.scores["consistency"] = round(float(consistency.score), 4)
                if not consistency.degraded and not consistency.passed:
                    semantic_failed = True
                    if consistency.critique:
                        decision.reasons.append(f"consistency: {consistency.reason}")
                        _append_critique(decision, consistency.critique)

            if storyboard_description:
                alignment = score_prompt_alignment(image_path, storyboard_description)
                decision.details.append({"alignment": alignment.to_dict()})
                decision.scores["prompt_alignment"] = round(float(alignment.score), 4)
                if not alignment.degraded and not alignment.passed:
                    semantic_failed = True
                    if alignment.critique:
                        decision.reasons.append(f"alignment: {alignment.reason}")
                        _append_critique(decision, alignment.critique)

        asset_ok = det.passed and not semantic_failed
        _finalize(decision, asset_ok, det)
    except Exception as exc:  # fail-safe: never block the workflow
        logger.warning("quality_gate.evaluate_image_asset failed (fail-safe pass): %s", exc)
        decision.passed = True
        decision.should_regenerate = False
        decision.reasons.append(f"gate error, fail-safe pass: {exc}")

    if persist:
        _persist_metadata(image_path, decision.to_dict())
    return decision


# ---------------------------------------------------------------------------
# Video stage
# ---------------------------------------------------------------------------

def evaluate_video_asset(
    video_path: Optional[str],
    *,
    requested_duration: Optional[float] = None,
    require_audio: bool = False,
    scene_description: Optional[str] = None,
    run_semantic: bool = True,
    attempt: int = 0,
    max_regenerate: int = DEFAULT_MAX_REGENERATE,
    persist: bool = True,
) -> QualityDecision:
    """Evaluate a single generated video clip and decide pass / regenerate.

    Runs Layer 1 (deterministic: duration, frame count, first-frame not black,
    optional audio) **always**; then, only when Layer 1 passes and
    ``run_semantic`` is ``True``, runs a single economical Layer 2 semantic
    judge on the whole clip via :func:`score_video_quality` (Qwen3-VL samples the
    video frames itself). This keeps the deterministic checks as the cheap first
    gate and adds one VLM call per clip per attempt. The regenerate cap still
    governs termination. Writes the combined scores into the clip's metadata.

    Args:
        video_path: Path to the generated video clip.
        requested_duration: Expected duration in seconds, if known.
        require_audio: Whether a missing audio track should fail this clip.
        scene_description: The scene/motion description the clip should depict.
            When ``None``, it is best-effort read from the clip's metadata
            sidecar (so callers that cannot pass it still get semantic judging);
            an empty result still runs a generic clip-quality check.
        run_semantic: Whether to run the (VLM) semantic video judge.
        attempt: Current regenerate attempt counter for the video stage.
        max_regenerate: Regenerate cap in force.
        persist: Whether to write scores into the asset metadata sidecar.

    Returns:
        A :class:`QualityDecision` (``stage == "video"``). Never raises.
    """
    decision = QualityDecision(stage="video", attempt=attempt, max_regenerate=max_regenerate)
    try:
        det = validate_video_file(
            video_path,
            requested_duration=requested_duration,
            require_audio=require_audio,
        )
        decision.details.append({"validator": det.to_dict()})
        decision.reasons.extend(det.reasons)

        semantic_failed = False
        if det.passed and run_semantic:
            description = scene_description
            if description is None:
                description = _read_scene_description(video_path)
            quality = score_video_quality(video_path, description)
            decision.details.append({"video_quality": quality.to_dict()})
            decision.scores["video_quality"] = round(float(quality.score), 4)
            if not quality.degraded and not quality.passed:
                semantic_failed = True
                if quality.reason:
                    decision.reasons.append(f"video_quality: {quality.reason}")
                _append_critique(
                    decision,
                    quality.critique
                    or "Regenerate the clip to remove artifacts and better match the scene.",
                )

        if not det.passed:
            _append_critique(
                decision,
                "Regenerate the video clip so it decodes cleanly, has the requested "
                "duration and a non-black opening frame.",
            )

        asset_ok = det.passed and not semantic_failed
        _finalize(decision, asset_ok, det)
    except Exception as exc:  # fail-safe
        logger.warning("quality_gate.evaluate_video_asset failed (fail-safe pass): %s", exc)
        decision.passed = True
        decision.should_regenerate = False
        decision.reasons.append(f"gate error, fail-safe pass: {exc}")

    if persist:
        _persist_metadata(video_path, decision.to_dict())
    return decision


# ---------------------------------------------------------------------------
# Final video (whole-video sanity)
# ---------------------------------------------------------------------------

def evaluate_final_video(
    video_path: Optional[str],
    *,
    requested_duration: Optional[float] = None,
    require_audio: bool = True,
    attempt: int = 0,
    max_regenerate: int = DEFAULT_MAX_REGENERATE,
    persist: bool = True,
) -> QualityDecision:
    """Whole-video sanity check after the edit/compose step.

    Verifies the final composited video is a real, non-black clip with a
    plausible duration and (by default) an audio track. This is deterministic —
    a cheap last line of defence before the run is declared done.

    Args:
        video_path: Path to the final composited video.
        requested_duration: Expected total duration in seconds, if known.
        require_audio: Whether a missing audio track fails the final video.
        attempt: Current regenerate attempt counter for the final stage.
        max_regenerate: Regenerate cap in force.
        persist: Whether to write scores into the asset metadata sidecar.

    Returns:
        A :class:`QualityDecision` (``stage == "final"``). Never raises.
    """
    decision = QualityDecision(stage="final", attempt=attempt, max_regenerate=max_regenerate)
    try:
        det = validate_video_file(
            video_path,
            requested_duration=requested_duration,
            require_audio=require_audio,
        )
        decision.details.append({"validator": det.to_dict()})
        decision.reasons.extend(det.reasons)
        if not det.passed:
            _append_critique(
                decision,
                "Re-compose the final video: ensure it is not black, has audio and "
                "matches the expected total duration.",
            )
        _finalize(decision, det.passed, det)
    except Exception as exc:  # fail-safe
        logger.warning("quality_gate.evaluate_final_video failed (fail-safe pass): %s", exc)
        decision.passed = True
        decision.should_regenerate = False
        decision.reasons.append(f"gate error, fail-safe pass: {exc}")

    if persist:
        _persist_metadata(video_path, decision.to_dict())
    return decision


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _read_scene_description(video_path: Optional[str]) -> Optional[str]:
    """Best-effort read of a scene/motion description from the clip's sidecar.

    Looks at the ``{video}.json`` metadata sidecar (written by
    ``BaseNode.save_asset_metadata``) for a plausible description field so
    semantic video judging works even when the caller cannot pass the storyboard
    text directly. Fail-safe: returns ``None`` on any problem.
    """
    if not video_path:
        return None
    base, _ = os.path.splitext(video_path)
    meta_path = f"{base}.json"
    try:
        if not os.path.exists(meta_path):
            return None
        with open(meta_path, "r", encoding="utf-8") as handle:
            meta = json.load(handle)
        if not isinstance(meta, dict):
            return None
        for key in (
            "video_description",
            "scene_description",
            "description",
            "prompt",
            "storyboard_description",
        ):
            value = meta.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    except Exception:  # pragma: no cover - defensive
        return None
    return None


def _append_critique(decision: QualityDecision, text: str) -> None:
    """Append a critique fragment to the decision, de-duplicating whitespace."""
    text = (text or "").strip()
    if not text:
        return
    decision.critique = (decision.critique + " " + text).strip() if decision.critique else text


def _finalize(decision: QualityDecision, asset_ok: bool, det: ValidationResult) -> None:
    """Apply the cap logic and set the final pass / regenerate flags.

    - If the asset is OK -> pass, no regenerate.
    - If not OK but the cap is reached -> forced pass (loop terminates), record
      the reason but do not regenerate.
    - If not OK and under the cap -> regenerate with critique.
    """
    # Surface a couple of measured values for convenience.
    if isinstance(det.measured, dict):
        for key in ("duration", "gray_variance", "first_frame_variance", "aspect"):
            if key in det.measured:
                decision.scores.setdefault(key, det.measured[key])

    if asset_ok:
        decision.passed = True
        decision.should_regenerate = False
        return

    if decision.cap_reached:
        decision.passed = True  # forced pass to guarantee termination
        decision.should_regenerate = False
        decision.reasons.append(
            f"regenerate cap reached ({decision.attempt}/{decision.max_regenerate}); "
            "proceeding despite quality issues"
        )
        return

    decision.passed = False
    decision.should_regenerate = True
