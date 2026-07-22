# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Artalor central prompt-template package (V2).

Single home for every prompt template used across the planner / analysis /
generation components and the image/video tools. Import the builders and
constants you need from the submodules or directly from this package:

    from domain_components.prompts import (
        build_ad_storyboard_template,
        build_consistency_instruction,
        build_video_prompt,
    )

Submodules:
    * ``text_prompts``  — planner prompts (product analysis, image understanding,
      story analysis, ad script, storyboards, monologues).
    * ``image_prompts`` — image-generation scene assembly + product-consistency
      instruction (parameterizable by style / mood / lighting, per provider).
    * ``video_prompts`` — video motion / first-last-frame prompt assembly and the
      canonical ambient-sound-only constraint.

Everything in this package is import-safe (no I/O / network at import time).
"""

from __future__ import annotations

from domain_components.prompts import text_prompts, image_prompts, video_prompts

# --- text planner prompts -------------------------------------------------
from domain_components.prompts.text_prompts import (
    PRODUCT_TRUTHFULNESS_RULE,
    AD_CRAFT_PRINCIPLES,
    AMBIENT_AUDIO_CONSTRAINT_BLOCK,
    PRODUCT_ANALYSIS_TEMPLATE,
    PRODUCT_ANALYSIS_TEMPLATE_BODY,
    build_product_image_analysis_instruction,
    IMAGE_UNDERSTANDING_TEMPLATE,
    IMAGE_UNDERSTANDING_TEMPLATE_BODY,
    IMAGE_UNDERSTANDING_MULTIMODAL_INSTRUCTION,
    build_image_understanding_instruction,
    STORY_ANALYSIS_TEMPLATE,
    STORY_ANALYSIS_TEMPLATE_BODY,
    build_ad_script_template,
    AD_SCRIPT_TEMPLATE,
    SHOT_PLAN_TEMPLATE,
    SHOT_PLAN_TEMPLATE_BODY,
    build_ad_storyboard_template,
    AD_STORYBOARD_TEMPLATE,
    build_story_storyboard_template,
    STORYBOARD_TEMPLATE,
    AD_MONOLOGUE_TEMPLATE,
    AD_MONOLOGUE_TEMPLATE_BODY,
    AD_SEGMENTED_MONOLOGUE_TEMPLATE,
    AD_SEGMENTED_MONOLOGUE_TEMPLATE_BODY,
    STORY_MONOLOGUE_TEMPLATE,
    STORY_MONOLOGUE_TEMPLATE_BODY,
    STORY_MONOLOGUE_TRANSLATION_TEMPLATE,
    STORY_MONOLOGUE_TRANSLATION_TEMPLATE_BODY,
    STORY_SEGMENTED_MONOLOGUE_TEMPLATE,
    STORY_SEGMENTED_MONOLOGUE_TEMPLATE_BODY,
)

# --- image-generation prompts ---------------------------------------------
from domain_components.prompts.image_prompts import (
    build_consistency_instruction,
    assemble_image_prompt,
    summarize_product_features,
)

# --- video-generation prompts ---------------------------------------------
from domain_components.prompts.video_prompts import (
    AMBIENT_SOUND_ONLY_CLAUSE,
    build_video_prompt,
    enrich_video_prompt,
)

__all__ = [
    "text_prompts",
    "image_prompts",
    "video_prompts",
    # text
    "PRODUCT_TRUTHFULNESS_RULE",
    "AD_CRAFT_PRINCIPLES",
    "AMBIENT_AUDIO_CONSTRAINT_BLOCK",
    "PRODUCT_ANALYSIS_TEMPLATE",
    "PRODUCT_ANALYSIS_TEMPLATE_BODY",
    "build_product_image_analysis_instruction",
    "IMAGE_UNDERSTANDING_TEMPLATE",
    "IMAGE_UNDERSTANDING_TEMPLATE_BODY",
    "IMAGE_UNDERSTANDING_MULTIMODAL_INSTRUCTION",
    "build_image_understanding_instruction",
    "STORY_ANALYSIS_TEMPLATE",
    "STORY_ANALYSIS_TEMPLATE_BODY",
    "build_ad_script_template",
    "AD_SCRIPT_TEMPLATE",
    "SHOT_PLAN_TEMPLATE",
    "SHOT_PLAN_TEMPLATE_BODY",
    "build_ad_storyboard_template",
    "AD_STORYBOARD_TEMPLATE",
    "build_story_storyboard_template",
    "STORYBOARD_TEMPLATE",
    "AD_MONOLOGUE_TEMPLATE",
    "AD_MONOLOGUE_TEMPLATE_BODY",
    "AD_SEGMENTED_MONOLOGUE_TEMPLATE",
    "AD_SEGMENTED_MONOLOGUE_TEMPLATE_BODY",
    "STORY_MONOLOGUE_TEMPLATE",
    "STORY_MONOLOGUE_TEMPLATE_BODY",
    "STORY_MONOLOGUE_TRANSLATION_TEMPLATE",
    "STORY_MONOLOGUE_TRANSLATION_TEMPLATE_BODY",
    "STORY_SEGMENTED_MONOLOGUE_TEMPLATE",
    "STORY_SEGMENTED_MONOLOGUE_TEMPLATE_BODY",
    # image
    "build_consistency_instruction",
    "assemble_image_prompt",
    "summarize_product_features",
    # video
    "AMBIENT_SOUND_ONLY_CLAUSE",
    "build_video_prompt",
    "enrich_video_prompt",
]
