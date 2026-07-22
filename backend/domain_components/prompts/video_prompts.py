# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Centralized *video-generation* prompt fragments for Artalor (V2).

The video tool (``modules/tools/video_gen.py``) currently forwards the storyboard
``video_description`` straight to the provider — the actual prompt *text* (motion
from first to last frame, and the ambient-sound-only rule) is authored upstream by
the storyboard designer. To keep prompt craft in ONE place this module provides:

* ``AMBIENT_SOUND_ONLY_CLAUSE`` — the canonical statement of the hard constraint
  that generated clips must contain ONLY ambient sound (no baked-in voice/music).
* ``build_video_prompt`` — assembles a motion prompt from a base description plus
  optional first/last-frame framing and camera guidance.
* ``enrich_video_prompt`` — an *opt-in, behaviour-preserving* pass that appends the
  ambient-sound-only clause only when it is not already present. It defaults to a
  no-op so existing call sites keep byte-for-byte identical prompts unless they
  explicitly ask for enrichment.

Everything here is a pure string builder — import-safe, no I/O.
"""

from __future__ import annotations

from typing import Optional


#: Canonical hard constraint: video clips must carry only ambient sound. This is
#: the same intent enforced in the ad-storyboard prompt; centralized so any code
#: assembling a raw video prompt can reuse the exact wording.
AMBIENT_SOUND_ONLY_CLAUSE = (
    "Audio: ambient and environmental sound only (footsteps, wind, water, "
    "product-interaction and room tone). No human voice, narration, speech, "
    "singing, music or voiceover — professional voiceover and music are added "
    "separately in post-production."
)


def _has_ambient_clause(text: str) -> bool:
    """Heuristically detect whether an ambient-audio constraint is already present."""
    low = (text or "").lower()
    return ("ambient" in low and ("no music" in low or "no voice" in low
                                  or "voiceover" in low or "no narration" in low))


def build_video_prompt(
    base_description: str,
    *,
    first_frame_description: Optional[str] = None,
    last_frame_description: Optional[str] = None,
    camera_movement: Optional[str] = None,
    include_ambient_clause: bool = False,
) -> str:
    """Assemble a first-to-last-frame motion prompt for video generation.

    Args:
        base_description: The core motion / action description (the storyboard's
            ``video_description``).
        first_frame_description: Optional description of the starting frame.
        last_frame_description: Optional description of the target end state.
        camera_movement: Optional camera-move guidance (push/pull/pan/tilt/static).
        include_ambient_clause: When ``True``, append the ambient-sound-only clause
            if not already present. Defaults to ``False`` to preserve existing
            behaviour for callers that author the clause themselves upstream.

    Returns:
        The assembled video prompt string.
    """
    parts = [base_description.strip()] if base_description else []
    if camera_movement:
        parts.append(f"Camera: {camera_movement}.")
    if first_frame_description:
        parts.append(f"Start frame: {first_frame_description}")
    if last_frame_description:
        parts.append(f"End state (final frame): {last_frame_description}")
    prompt = " ".join(p for p in parts if p).strip()

    if include_ambient_clause and not _has_ambient_clause(prompt):
        prompt = f"{prompt} {AMBIENT_SOUND_ONLY_CLAUSE}".strip()
    return prompt


def enrich_video_prompt(prompt: str, *, ensure_ambient: bool = False) -> str:
    """Optionally reinforce a video prompt with the ambient-sound-only clause.

    This is deliberately a **no-op by default** so it can be dropped into the
    video tool's prompt-construction path without changing any existing output.
    When ``ensure_ambient=True`` it appends the canonical ambient clause only if
    the prompt does not already express that constraint (idempotent).

    Args:
        prompt: The incoming video prompt (usually the storyboard video_description).
        ensure_ambient: When ``True``, guarantee the ambient-sound-only constraint
            is present.

    Returns:
        The (possibly enriched) prompt. Identical to the input when
        ``ensure_ambient`` is ``False``.
    """
    if not prompt:
        return prompt
    if ensure_ambient and not _has_ambient_clause(prompt):
        return f"{prompt.rstrip()} {AMBIENT_SOUND_ONLY_CLAUSE}"
    return prompt


__all__ = [
    "AMBIENT_SOUND_ONLY_CLAUSE",
    "build_video_prompt",
    "enrich_video_prompt",
]
