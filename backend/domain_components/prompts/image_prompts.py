# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Centralized *image-generation* prompt fragments for Artalor (V2).

The image tools (``modules/tools/image_gen.py``) previously hard-coded three
slightly different "maintain product consistency" suffixes — one per provider
(OpenAI/GPT image edit, Kling, Replicate). Those diverged in wording and were
impossible to tune in one place.

This module centralizes them into ONE parameterizable builder,
``build_consistency_instruction``, plus a small ``assemble_image_prompt`` helper
that joins a scene prompt with the consistency instruction. Provider-specific
phrasing (short for Kling's 500-char budget, verbose for Replicate, edit-style
for GPT) is expressed through the ``variant`` argument so the *intent* stays
identical everywhere while respecting each API's constraints.

Everything here is a pure string builder — import-safe, no I/O.
"""

from __future__ import annotations

from typing import Iterable, Optional


#: The single source of truth for what "product consistency" means. Every
#: provider variant is a rendering of this same intent.
_CONSISTENCY_INTENT = (
    "maintain EXACT product consistency with the reference image(s): identical "
    "shape, colours, materials, distinctive features and brand elements"
)


def _style_clause(
    style: Optional[str] = None,
    mood: Optional[str] = None,
    lighting: Optional[str] = None,
) -> str:
    """Render an optional creative-direction clause (style / mood / lighting).

    These parameters let the caller steer the *scene* aesthetic WITHOUT loosening
    product identity — they describe the environment around the product, not the
    product itself.

    Args:
        style: Overall visual style (e.g. "modern minimalist", "cinematic").
        mood: Emotional atmosphere (e.g. "warm", "energetic", "premium calm").
        lighting: Lighting direction (e.g. "soft daylight", "dramatic rim light").

    Returns:
        A trailing clause beginning with a space, or an empty string if nothing
        was supplied.
    """
    parts = []
    if style:
        parts.append(f"visual style: {style}")
    if mood:
        parts.append(f"mood: {mood}")
    if lighting:
        parts.append(f"lighting: {lighting}")
    if not parts:
        return ""
    return " Render the surrounding scene with " + "; ".join(parts) + \
           " while keeping the product itself unchanged."


def build_consistency_instruction(
    *,
    variant: str = "default",
    style: Optional[str] = None,
    mood: Optional[str] = None,
    lighting: Optional[str] = None,
    product_features: Optional[str] = None,
) -> str:
    """Build a product-consistency instruction for image generation.

    All variants encode the SAME intent (preserve exact product identity) but are
    phrased for a specific provider / call style. Optional ``style``/``mood``/
    ``lighting`` steer the *scene* aesthetic; ``product_features`` can inline the
    key features that must be preserved for extra grounding.

    Args:
        variant: One of ``"default"``, ``"gpt_edit"``, ``"kling"``,
            ``"replicate"``. Unknown values fall back to ``"default"``.
        style: Optional scene visual style (does not alter the product).
        mood: Optional scene mood (does not alter the product).
        lighting: Optional scene lighting (does not alter the product).
        product_features: Optional short description of the product's key features
            to reinforce (e.g. from the reference-image analysis).

    Returns:
        A ready-to-append instruction string. ``kling`` is kept deliberately terse
        to respect Kling's ~500-character prompt budget.
    """
    creative = _style_clause(style, mood, lighting)
    feature_clause = (
        f" Key product features to preserve: {product_features}."
        if product_features
        else ""
    )

    if variant == "gpt_edit":
        # Appended to an images.edit() prompt; the reference image IS the edit base.
        return (
            f" Maintain EXACT product consistency with the reference image: "
            f"same shape, colours, materials, distinctive features, brand elements. "
            f"Do NOT modify the product appearance.{feature_clause}{creative}"
        )

    if variant == "kling":
        # Terse form for Kling's short prompt budget (subject-fidelity mode).
        base = (
            "Based on the reference image, "
            f"{_CONSISTENCY_INTENT}."
        )
        # Keep creative direction minimal here to protect the char budget.
        if style or mood:
            hint = ", ".join(x for x in (style, mood) if x)
            base += f" Scene: {hint}."
        return base

    if variant == "replicate":
        return (
            "\n\nIMPORTANT: Use the reference image(s) to "
            f"{_CONSISTENCY_INTENT}. The product/subject MUST match the reference "
            "precisely; do NOT modify or reimagine it — keep identical visual "
            f"characteristics.{feature_clause}{creative}"
        )

    # default
    return (
        f"Based on the reference image(s), {_CONSISTENCY_INTENT}. "
        f"Do NOT modify the product appearance.{feature_clause}{creative}"
    )


def assemble_image_prompt(
    scene_prompt: str,
    *,
    variant: str = "default",
    has_reference: bool = True,
    style: Optional[str] = None,
    mood: Optional[str] = None,
    lighting: Optional[str] = None,
    product_features: Optional[str] = None,
    separator: str = " ",
) -> str:
    """Join a scene prompt with the product-consistency instruction.

    When ``has_reference`` is ``False`` the scene prompt is returned unchanged
    (there is no product to stay consistent with).

    Args:
        scene_prompt: The base scene / creative description.
        variant: Consistency-instruction variant (see ``build_consistency_instruction``).
        has_reference: Whether a reference image is present.
        style: Optional scene visual style.
        mood: Optional scene mood.
        lighting: Optional scene lighting.
        product_features: Optional key product features to reinforce.
        separator: String placed between scene prompt and instruction.

    Returns:
        The assembled prompt string.
    """
    if not has_reference:
        return scene_prompt
    instruction = build_consistency_instruction(
        variant=variant,
        style=style,
        mood=mood,
        lighting=lighting,
        product_features=product_features,
    )
    return f"{scene_prompt}{separator}{instruction}"


def summarize_product_features(features: Iterable) -> str:
    """Best-effort compact rendering of product features for prompt grounding.

    Accepts a list of strings or dicts (e.g. reference-image descriptions) and
    returns a short comma-joined summary suitable for inlining into a prompt.

    Args:
        features: Iterable of feature strings or dicts.

    Returns:
        A compact string, or an empty string if nothing usable is provided.
    """
    if not features:
        return ""
    out = []
    for f in features:
        if isinstance(f, dict):
            val = (
                f.get("distinctive_features")
                or f.get("summary")
                or f.get("feature_description")
                or f.get("feature_name")
            )
            if val:
                out.append(str(val))
        elif f:
            out.append(str(f))
    return ", ".join(out)


__all__ = [
    "build_consistency_instruction",
    "assemble_image_prompt",
    "summarize_product_features",
]
