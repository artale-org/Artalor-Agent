# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Layer 2 — VLM semantic critics (the core new capability).

These critics reuse the same multimodal LLM that :mod:`image_understander` uses
to *look back* at generated results and answer the questions the pipeline could
previously only *assert* in prompts (``MAINTAIN EXACT ...``) but never verify:

- :func:`score_image_consistency` — given the structured product description
  extracted from the uploaded reference image, does the generated image preserve
  the product's shape / color / material / distinctive features?
- :func:`score_prompt_alignment` — does the generated image match its storyboard
  description (scene, composition, subject, action)?

Both feed the image to the model as a base64 data URI (mirroring
``image_understander.ReferenceImageDescriber``) and use structured output.

Robustness contract: **never crash the workflow.** Any error (missing key,
model error, undecodable image) returns a *neutral pass* critique
(``score == neutral_score``, ``passed=True``) with the failure recorded in
``reason``. Callers must be able to trust that a returned object is always well
formed.
"""

from __future__ import annotations

import base64
import logging
import mimetypes
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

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
            ``"prompt_alignment"``).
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


class _ConsistencyOutput(BaseModel):
    """Structured schema the VLM fills for a consistency judgement."""

    consistency_score: float = Field(
        description="0.0-1.0 score for how well the generated image preserves the "
        "reference product's shape, color, material and distinctive features."
    )
    shape_match: bool = Field(description="Does the product shape/structure match the reference?")
    color_match: bool = Field(description="Does the product color scheme match the reference?")
    material_match: bool = Field(description="Does the material/texture match the reference?")
    reasoning: str = Field(description="Brief justification for the score.")
    critique: str = Field(
        description="Concrete, actionable guidance to fix any mismatch on regeneration. "
        "Empty string if the product is faithfully preserved."
    )


class _AlignmentOutput(BaseModel):
    """Structured schema the VLM fills for a prompt/storyboard alignment judgement."""

    alignment_score: float = Field(
        description="0.0-1.0 score for how well the generated image/frame matches the "
        "requested storyboard description (scene, subject, composition, action)."
    )
    subject_present: bool = Field(description="Is the intended subject present?")
    scene_match: bool = Field(description="Does the scene/setting match the description?")
    technical_quality_ok: bool = Field(
        description="Is the image free of obvious blur, artifacts or distortion?"
    )
    reasoning: str = Field(description="Brief justification for the score.")
    critique: str = Field(
        description="Concrete, actionable guidance to better match the description on "
        "regeneration. Empty string if well aligned."
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_chat_model():
    """Lazily build the multimodal chat model (import-safe, no side effects).

    Reuses the exact client factory the analyzers use so behaviour and
    ``OPENAI_API_KEY`` handling stay consistent. Returns ``None`` if the model
    cannot be constructed (e.g. missing key), so callers degrade to neutral.
    """
    try:
        # Local import keeps this module import-safe (no client built at import).
        import sys

        here = os.path.dirname(__file__)
        modules_root = os.path.join(here, "..", "..")
        if modules_root not in sys.path:
            sys.path.append(modules_root)
        from modules.tools.utils import get_llm_client

        # temperature=0 -> deterministic, economical judgements.
        return get_llm_client(temperature=0)
    except Exception as exc:  # pragma: no cover - depends on env
        logger.warning("VLM critic: could not build chat model: %s", exc)
        return None


def _image_to_data_uri(image_path: str) -> Optional[str]:
    """Encode an image file as a base64 data URI (mirrors image_understander)."""
    try:
        mime, _ = mimetypes.guess_type(image_path)
        if mime is None:
            mime = "image/png"
        with open(image_path, "rb") as handle:
            b64 = base64.b64encode(handle.read()).decode("utf-8")
        return f"data:{mime};base64,{b64}"
    except Exception as exc:
        logger.warning("VLM critic: failed to read image %s: %s", image_path, exc)
        return None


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


def _invoke_structured(model, schema, instruction: str, data_uri: str):
    """Invoke the model with an image + instruction and structured output.

    Returns the parsed pydantic object, or ``None`` on any error.
    """
    try:
        from langchain_core.messages import HumanMessage

        message = HumanMessage(
            content=[
                {"type": "text", "text": instruction},
                {"type": "image_url", "image_url": {"url": data_uri}},
            ]
        )
        return model.with_structured_output(schema).invoke([message])
    except Exception as exc:
        logger.warning("VLM critic: model invocation failed: %s", exc)
        return None


def _clamp(score: Any) -> float:
    """Clamp an arbitrary model-provided score into ``[0.0, 1.0]``."""
    try:
        value = float(score)
    except (TypeError, ValueError):
        return NEUTRAL_SCORE
    return max(0.0, min(1.0, value))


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
    multimodal LLM and asks for a structured consistency judgement.

    Args:
        image_path: Path to the generated image to critique.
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

    if not image_path or not os.path.exists(image_path):
        critique.reason = "generated image missing; cannot score consistency (fail-safe pass)"
        critique.degraded = True
        return critique

    data_uri = _image_to_data_uri(image_path)
    if data_uri is None:
        critique.reason = "could not read generated image (fail-safe pass)"
        critique.degraded = True
        return critique

    model = _get_chat_model()
    if model is None:
        critique.reason = "multimodal model unavailable (fail-safe pass)"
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
        "If anything is off, give concrete guidance in `critique` describing exactly what to "
        "fix so a regeneration would match (e.g. 'strap should be gold not silver')."
    )

    parsed = _invoke_structured(model, _ConsistencyOutput, instruction, data_uri)
    if parsed is None:
        critique.reason = "model returned no parseable result (fail-safe pass)"
        critique.degraded = True
        return critique

    critique.score = _clamp(parsed.consistency_score)
    critique.passed = critique.score >= pass_threshold
    critique.reason = parsed.reasoning or ""
    critique.critique = (parsed.critique or "").strip()
    return critique


def score_prompt_alignment(
    image_path: Optional[str],
    description: Optional[str],
    pass_threshold: float = 0.55,
) -> SemanticCritique:
    """Score how well a generated image matches its storyboard description.

    Args:
        image_path: Path to the generated image to critique.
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

    if not image_path or not os.path.exists(image_path):
        critique.reason = "generated image missing; cannot score alignment (fail-safe pass)"
        critique.degraded = True
        return critique

    data_uri = _image_to_data_uri(image_path)
    if data_uri is None:
        critique.reason = "could not read generated image (fail-safe pass)"
        critique.degraded = True
        return critique

    model = _get_chat_model()
    if model is None:
        critique.reason = "multimodal model unavailable (fail-safe pass)"
        critique.degraded = True
        return critique

    instruction = (
        "You are a storyboard alignment inspector for an AI video pipeline. The attached "
        "GENERATED image is meant to depict the following scene description.\n\n"
        f"INTENDED SCENE DESCRIPTION:\n{str(description).strip()}\n\n"
        "Judge whether the image shows the intended subject, scene/setting and action, and "
        "whether it is technically clean (no obvious blur, artifacts or distortion). "
        "Score 1.0 = perfect depiction, 0.0 = unrelated. If off, give concrete guidance in "
        "`critique` describing what to add/remove/change so a regeneration matches."
    )

    parsed = _invoke_structured(model, _AlignmentOutput, instruction, data_uri)
    if parsed is None:
        critique.reason = "model returned no parseable result (fail-safe pass)"
        critique.degraded = True
        return critique

    critique.score = _clamp(parsed.alignment_score)
    critique.passed = critique.score >= pass_threshold
    critique.reason = parsed.reasoning or ""
    bits: List[str] = []
    if (parsed.critique or "").strip():
        bits.append(parsed.critique.strip())
    if not parsed.technical_quality_ok:
        bits.append("Improve technical quality: remove blur/artifacts/distortion.")
    critique.critique = " ".join(bits)
    return critique
