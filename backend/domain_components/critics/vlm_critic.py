# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Layer 2 — VLM semantic critics (the core new capability).

These critics *look back* at generated results with an open **VLM judge served
on Replicate** (default ``lucataco/qwen3-vl-8b-instruct``) and answer the
questions the pipeline could previously only *assert* in prompts
(``MAINTAIN EXACT ...``) but never verify:

- :func:`score_image_consistency` — given the structured product description
  extracted from the uploaded reference image, does the generated image preserve
  the product's shape / color / material / distinctive features?
- :func:`score_prompt_alignment` — does the generated image match its storyboard
  description (scene, composition, subject, action)?
- :func:`score_video_quality` — does a generated **video clip** match the
  intended scene/motion and is it free of obvious artifacts? Qwen3-VL natively
  samples the video's frames, so one call judges the whole clip.

All three route through :mod:`domain_components.critics.vlm_backend`
(:func:`~domain_components.critics.vlm_backend.judge_media`), which uses W1's
reliability layer for the Replicate call. Because the Replicate VLM returns a
**plain string** (there is no structured-output mode), each critic asks the
model to answer in a strict, parseable format —

    SCORE: <float 0-1>
    REASON: <one short sentence>
    CRITIQUE: <actionable fix, or "none">

— and parses the score / critique robustly with regex
(:func:`~domain_components.critics.vlm_backend.parse_score`).

Robustness contract: **never crash the workflow.** Any error (missing key,
model error, undecodable media, unparseable answer) returns a *neutral pass*
critique (``score == neutral_score``, ``passed=True``, ``degraded=True``) with
the failure recorded in ``reason``. Callers can always trust that a returned
object is well formed.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

logger = logging.getLogger("artalor.critics.vlm")

# Neutral score returned when a critic cannot make a real judgement. Chosen so it
# sits at/above a typical pass threshold (0.6) — a broken critic never triggers
# an (expensive) regeneration.
NEUTRAL_SCORE: float = 0.7


@dataclass
class SemanticCritique:
    """Result of a single VLM critic call.

    Attributes:
        dimension: Which critic produced this (``"consistency"`` /
            ``"prompt_alignment"`` / ``"video_quality"``).
        score: Quality score in ``[0.0, 1.0]`` (higher is better).
        passed: Whether the score cleared the critic's own threshold.
        reason: Short natural-language justification (or the failure reason when
            the critic degraded to neutral).
        critique: Actionable feedback usable to augment the prompt on retry
            (empty when the asset passes).
        degraded: ``True`` when the critic could not run and returned a neutral
            fail-safe result.
    """

    dimension: str
    score: float = NEUTRAL_SCORE
    passed: bool = True
    reason: str = ""
    critique: str = ""
    degraded: bool = False

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to a plain dict for JSON metadata persistence."""
        return {
            "dimension": self.dimension,
            "score": round(float(self.score), 4),
            "passed": bool(self.passed),
            "reason": self.reason,
            "critique": self.critique,
            "degraded": self.degraded,
        }


# ---------------------------------------------------------------------------
# Prompt-format contract shared by all critics
# ---------------------------------------------------------------------------

# Appended to every judge instruction so the plain-text answer is parseable.
_ANSWER_FORMAT = (
    "\n\nAnswer in EXACTLY this format and nothing else:\n"
    "SCORE: <a single number from 0.0 to 1.0, higher is better>\n"
    "REASON: <one short sentence>\n"
    "CRITIQUE: <one concrete, actionable fix for a regeneration, or the word "
    "'none' if the asset is good>"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _format_product_features(product_description: Any) -> str:
    """Flatten the structured image-understanding description into a text block.

    Accepts either a single description dict, a list of them, or the full
    ``ImageUnderstandingResult`` dict (``{"descriptions": [...]}``). Returns an
    empty string when nothing usable is present.
    """
    descriptions: List[dict] = []
    if isinstance(product_description, dict):
        if "descriptions" in product_description and isinstance(product_description["descriptions"], list):
            descriptions = [d for d in product_description["descriptions"] if isinstance(d, dict)]
        else:
            descriptions = [product_description]
    elif isinstance(product_description, list):
        descriptions = [d for d in product_description if isinstance(d, dict)]

    if not descriptions:
        return ""

    keys = [
        ("product_category", "Product"),
        ("brand_info", "Brand"),
        ("shape_structure", "Shape/structure"),
        ("color_scheme", "Color scheme"),
        ("material_texture", "Material/texture"),
        ("distinctive_features", "Distinctive features"),
        ("size_proportion", "Proportions"),
    ]
    blocks: List[str] = []
    for desc in descriptions:
        parts = [f"{label}: {desc[key]}" for key, label in keys if desc.get(key)]
        if parts:
            blocks.append(" | ".join(parts))
    return "\n".join(blocks)


def _judge_to_critique(
    dimension: str,
    media_path: Optional[str],
    instruction: str,
    pass_threshold: float,
    *,
    is_video: bool = False,
    fps: Optional[float] = None,
    extra_critique_if_below: str = "",
) -> SemanticCritique:
    """Run one Replicate VLM judge call and parse it into a :class:`SemanticCritique`.

    Centralizes the fail-safe contract: any missing media, unavailable backend,
    or unparseable answer degrades to a neutral pass (``degraded=True``). The
    ``instruction`` should already describe what to judge; the strict answer
    format is appended here.

    Args:
        dimension: Critic dimension label for the result.
        media_path: Local path / data URI / URL of the media to judge.
        instruction: The judging instruction (without the answer-format footer).
        pass_threshold: Score at/above which the asset passes.
        is_video: Whether the media is a video clip.
        fps: Optional video sampling fps override.
        extra_critique_if_below: Extra critique text appended when the asset
            fails (e.g. a generic technical-quality hint).

    Returns:
        A well-formed :class:`SemanticCritique`.
    """
    critique = SemanticCritique(dimension=dimension)

    if not media_path or (
        not str(media_path).lower().startswith(("data:", "http://", "https://"))
        and not os.path.exists(media_path)
    ):
        critique.reason = "media missing; cannot score (fail-safe pass)"
        critique.degraded = True
        return critique

    # Local import keeps this module import-safe (no backend built at import).
    try:
        from .vlm_backend import judge_media, parse_score, parse_reason, parse_critique
    except Exception as exc:  # pragma: no cover - defensive
        critique.reason = f"vlm backend unavailable (fail-safe pass): {exc}"
        critique.degraded = True
        return critique

    raw = judge_media(media_path, instruction + _ANSWER_FORMAT, is_video=is_video, fps=fps)
    if not raw:
        critique.reason = "VLM judge returned no output (fail-safe pass)"
        critique.degraded = True
        return critique

    score = parse_score(raw)
    if score is None:
        # Unparseable answer -> do not risk a false regeneration.
        critique.reason = "VLM answer not parseable into a score (fail-safe pass); " + raw[:160]
        critique.degraded = True
        return critique

    critique.score = score
    critique.passed = score >= pass_threshold
    critique.reason = parse_reason(raw)
    bits: List[str] = []
    fix = parse_critique(raw)
    if fix and fix.strip().lower() not in ("none", "n/a", "na", "-"):
        bits.append(fix.strip())
    if not critique.passed and extra_critique_if_below:
        bits.append(extra_critique_if_below)
    critique.critique = " ".join(bits).strip()
    return critique


# ---------------------------------------------------------------------------
# Public critics
# ---------------------------------------------------------------------------

def score_image_consistency(
    image_path: Optional[str],
    product_description: Any,
    pass_threshold: float = 0.6,
) -> SemanticCritique:
    """Score how well a generated image preserves the reference product.

    This closes the verification gap where prompts demand ``MAINTAIN EXACT
    PRODUCT ...`` but nothing checked the result. Feeds the structured product
    description (from :mod:`image_understander`) plus the generated image to the
    Replicate VLM judge and parses a consistency score from its answer.

    Args:
        image_path: Path (or URL / data URI) to the generated image to critique.
        product_description: Structured product description (dict / list / full
            ``ImageUnderstandingResult``) from the reference image analysis.
        pass_threshold: Score at/above which the image is considered consistent.

    Returns:
        A :class:`SemanticCritique` (``dimension == "consistency"``). Always well
        formed; degrades to a neutral pass on any failure.
    """
    critique = SemanticCritique(dimension="consistency")

    features = _format_product_features(product_description)
    if not features:
        # No reference product to compare against -> nothing to verify: pass.
        critique.reason = "no structured product description available; consistency check skipped"
        critique.degraded = True
        return critique

    instruction = (
        "You are a strict product-consistency inspector for an AI ad/video pipeline.\n"
        "Below are the REFERENCE PRODUCT specifications extracted from the customer's "
        "uploaded photo. Compare the attached GENERATED image against them.\n\n"
        f"REFERENCE PRODUCT SPECS:\n{features}\n\n"
        "Judge ONLY the product's identity: shape/structure, color scheme, material/texture "
        "and distinctive features (logo, patterns, hardware). Ignore background, lighting and "
        "camera angle. Score 1.0 = identical product, 0.0 = clearly a different product. "
        "If anything is off, the CRITIQUE must describe exactly what to fix so a regeneration "
        "would match (e.g. 'strap should be gold not silver')."
    )
    return _judge_to_critique("consistency", image_path, instruction, pass_threshold)


def score_prompt_alignment(
    image_path: Optional[str],
    description: Optional[str],
    pass_threshold: float = 0.55,
) -> SemanticCritique:
    """Score how well a generated image matches its storyboard description.

    Args:
        image_path: Path (or URL / data URI) to the generated image to critique.
        description: The storyboard / scene description the image should depict.
        pass_threshold: Score at/above which the image is considered aligned.

    Returns:
        A :class:`SemanticCritique` (``dimension == "prompt_alignment"``). Always
        well formed; degrades to a neutral pass on any failure.
    """
    critique = SemanticCritique(dimension="prompt_alignment")

    if not description or not str(description).strip():
        critique.reason = "no storyboard description available; alignment check skipped"
        critique.degraded = True
        return critique

    instruction = (
        "You are a storyboard alignment inspector for an AI video pipeline. The attached "
        "GENERATED image is meant to depict the following scene description.\n\n"
        f"INTENDED SCENE DESCRIPTION:\n{str(description).strip()}\n\n"
        "Judge whether the image shows the intended subject, scene/setting and action, and "
        "whether it is technically clean (no obvious blur, artifacts or distortion). "
        "Score 1.0 = perfect depiction, 0.0 = unrelated. If off, the CRITIQUE must describe "
        "what to add/remove/change so a regeneration matches."
    )
    return _judge_to_critique(
        "prompt_alignment",
        image_path,
        instruction,
        pass_threshold,
        extra_critique_if_below="Improve technical quality: remove blur/artifacts/distortion.",
    )


def score_video_quality(
    video_path: Optional[str],
    description: Optional[str],
    pass_threshold: float = 0.5,
    *,
    fps: Optional[float] = None,
) -> SemanticCritique:
    """Score whether a generated video clip matches the intended scene/motion.

    Feeds the whole VIDEO to the Replicate VLM judge (Qwen3-VL natively samples
    the video's frames via ``video_fps``), so a single economical call judges
    the clip's semantic alignment *and* obvious temporal artifacts (flicker,
    morphing, frozen frames, warping). Fail-safe: any problem degrades to a
    neutral pass so a broken judge never blocks video creation.

    Args:
        video_path: Path (or URL / data URI) to the generated video clip.
        description: The scene/motion description the clip should depict. When
            absent, the judge still checks generic clip quality/artifacts.
        pass_threshold: Score at/above which the clip is considered acceptable.
            Kept low (0.5) so only clearly-broken clips trigger a regeneration.
        fps: Optional override for the frames-per-second the model samples.

    Returns:
        A :class:`SemanticCritique` (``dimension == "video_quality"``). Always
        well formed; degrades to a neutral pass on any failure.
    """
    scene = (str(description).strip() if description else "")
    if scene:
        intent_block = (
            "The clip is meant to depict the following scene/motion:\n\n"
            f"INTENDED SCENE/MOTION:\n{scene}\n\n"
        )
    else:
        intent_block = "No explicit scene description is available; judge generic clip quality.\n\n"

    instruction = (
        "You are a video-clip quality inspector for an AI video pipeline. You are shown frames "
        "sampled from a short GENERATED video clip.\n\n"
        f"{intent_block}"
        "Judge whether the clip shows the intended subject/scene and plausible, coherent motion, "
        "and whether it is free of obvious artifacts (flicker, morphing/warping, frozen or "
        "duplicated frames, melting objects, severe distortion). "
        "Score 1.0 = clean clip matching the intent, 0.0 = broken or unrelated. "
        "If off, the CRITIQUE must describe what to fix so a regeneration is better "
        "(e.g. 'reduce warping on the product', 'add the described camera pan')."
    )
    return _judge_to_critique(
        "video_quality",
        video_path,
        instruction,
        pass_threshold,
        is_video=True,
        fps=fps,
        extra_critique_if_below=(
            "Regenerate the clip to remove temporal artifacts and better match the "
            "intended scene and motion."
        ),
    )
