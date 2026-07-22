# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Artalor v1 — automatic quality-feedback critics (Direction B).

This package turns Artalor from a blind generation pipeline into an
*agent-centric* system whose generated assets are automatically inspected and,
when quality is poor, regenerated with a targeted critique.

Three layers, each usable independently and all import-safe (no network / file
side effects at import time):

- ``deterministic_validators`` (Layer 1): cheap, no-LLM read-back checks on the
  produced files (image resolution / not-blank, video duration / first-frame /
  audio track, audio duration / silence / sample-rate).
- ``vlm_backend`` + ``vlm_critic`` (Layer 2): use an open **VLM judge served on
  Replicate** (default ``lucataco/qwen3-vl-8b-instruct``) to *look back* at
  generated results and score product consistency, prompt/storyboard alignment,
  and video-clip quality (Qwen3-VL samples video frames natively).
- ``quality_gate`` (Layer 3): combine Layer 1 + Layer 2 into a pass /
  regenerate-with-critique decision, enforce a config-driven regenerate cap so
  loops always terminate, and persist scores into the asset metadata.

Design contract: **critics fail SAFE.** Any exception inside a critic degrades
to a passing result (with a logged warning) instead of crashing the workflow —
a broken critic must never block video creation.
"""

from .deterministic_validators import (
    ValidationResult,
    validate_image_file,
    validate_video_file,
    validate_audio_file,
)
from .vlm_critic import (
    SemanticCritique,
    score_image_consistency,
    score_prompt_alignment,
    score_video_quality,
)
from .vlm_backend import judge_media, load_judge_config, parse_score
from .quality_gate import (
    QualityDecision,
    evaluate_image_asset,
    evaluate_video_asset,
    evaluate_final_video,
    get_regenerate_cap,
    build_critique_prompt_suffix,
)

__all__ = [
    # Layer 1
    "ValidationResult",
    "validate_image_file",
    "validate_video_file",
    "validate_audio_file",
    # Layer 2
    "SemanticCritique",
    "score_image_consistency",
    "score_prompt_alignment",
    "score_video_quality",
    "judge_media",
    "load_judge_config",
    "parse_score",
    # Layer 3
    "QualityDecision",
    "evaluate_image_asset",
    "evaluate_video_asset",
    "evaluate_final_video",
    "get_regenerate_cap",
    "build_critique_prompt_suffix",
]
