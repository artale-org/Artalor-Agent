# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Shared reflection layer for Artalor planners (W3, Direction A).

This module turns single-shot planner LLM calls into a small, self-contained
reflective loop:

    plan = generate()                       # first pass
    for _ in range(MAX_REFLECT):
        critique = critique(plan)           # structured self-critique
        if critique.score >= THRESHOLD:
            break
        plan = generate(critique=critique)  # regenerate incorporating feedback

The loop lives *inside* the planner component. It does NOT add graph edges
(that is W2's territory). It is deliberately economical (small ``MAX_REFLECT``
cap) and **fails safe**: if the critique LLM call raises, we log a warning and
return the best plan produced so far, never crashing the workflow.

Caps and thresholds are config-driven through environment variables with safe
defaults, so operators can tune behaviour without editing code:

======================================  =========  =======================
Environment variable                    Default    Meaning
======================================  =========  =======================
``ARTALOR_REFLECT_ENABLED``             ``1``      Master on/off switch.
``ARTALOR_REFLECT_MAX``                 ``2``      Max regenerate iterations.
``ARTALOR_REFLECT_THRESHOLD``           ``7.0``    Accept score (0-10 scale).
======================================  =========  =======================

Per-planner overrides are also supported, e.g.
``ARTALOR_REFLECT_MAX__PRODUCT_ANALYSIS`` overrides ``ARTALOR_REFLECT_MAX``
for the planner whose ``kind`` is ``"product_analysis"``.
"""

from __future__ import annotations

import os
from typing import Any, Callable, List, Optional

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Structured critique schema
# ---------------------------------------------------------------------------
class PlanCritique(BaseModel):
    """Structured self-critique produced by the reflection LLM call."""

    score: float = Field(
        description="Overall plan quality on a 0-10 scale (10 = excellent, ready to ship)."
    )
    issues: List[str] = Field(
        default_factory=list,
        description="Concrete, actionable problems the next revision must fix.",
    )
    suggestions: List[str] = Field(
        default_factory=list,
        description="Concrete improvements to apply in the next revision.",
    )
    verdict: str = Field(
        default="",
        description="One-line summary judgement of the plan quality.",
    )


# ---------------------------------------------------------------------------
# Config helpers (env-driven, safe defaults, import-safe)
# ---------------------------------------------------------------------------
_DEFAULT_MAX_REFLECT = 2
_DEFAULT_THRESHOLD = 7.0


def _env(name: str, kind: Optional[str]) -> Optional[str]:
    """Look up ``name`` with an optional per-planner ``__KIND`` override."""
    if kind:
        specific = os.environ.get(f"{name}__{kind.upper()}")
        if specific is not None:
            return specific
    return os.environ.get(name)


def reflection_enabled(kind: Optional[str] = None) -> bool:
    """Return whether reflection is enabled (default: True)."""
    raw = _env("ARTALOR_REFLECT_ENABLED", kind)
    if raw is None:
        return True
    return str(raw).strip().lower() not in ("0", "false", "no", "off", "")


def max_reflect(kind: Optional[str] = None) -> int:
    """Return the max number of regenerate iterations (default: 2, floored at 0)."""
    raw = _env("ARTALOR_REFLECT_MAX", kind)
    if raw is None:
        return _DEFAULT_MAX_REFLECT
    try:
        return max(0, int(float(raw)))
    except (TypeError, ValueError):
        return _DEFAULT_MAX_REFLECT


def reflect_threshold(kind: Optional[str] = None) -> float:
    """Return the accept-score threshold on a 0-10 scale (default: 7.0)."""
    raw = _env("ARTALOR_REFLECT_THRESHOLD", kind)
    if raw is None:
        return _DEFAULT_THRESHOLD
    try:
        return float(raw)
    except (TypeError, ValueError):
        return _DEFAULT_THRESHOLD


# ---------------------------------------------------------------------------
# Critique prompt bank per planner kind
# ---------------------------------------------------------------------------
_CRITIQUE_FOCUS = {
    "product_analysis": (
        "Judge whether the analysis is genuinely grounded in the actual product "
        "image and requirement: are the category, visual style and colours read "
        "from what is visible (not guessed from text)? Are the selling points real "
        "differentiators rather than restated features? Are mood keywords and "
        "target audience specific enough to change a creative decision rather than "
        "generic filler?"
    ),
    "storyboard_design": (
        "Judge the storyboard as a director would: (1) does the opening frame hook "
        "in the first beat and does one core message carry through to a clear CTA "
        "frame? (2) are shot types and camera moves varied and purposeful, not "
        "repetitive? (3) does the shot count and per-frame duration fit the target "
        "runtime? (4) does every frame preserve exact product identity from the "
        "reference (shape, colour, material, branding)? (5) do video descriptions "
        "keep the ambient-sound-only rule (no baked-in voice/music)? (6) is the "
        "visual style coherent frame to frame?"
    ),
    "segmented_monologue": (
        "Judge the segmented voiceover: (1) does each segment respect its target "
        "word-count / spoken-duration window? (2) do the segments flow as one "
        "coherent narration when concatenated, without repeated intros/outros or "
        "filler? (3) is each segment matched to its clip's on-screen action? (4) do "
        "the segments together cover the key selling points and does the final "
        "segment land a single clear call to action?"
    ),
}

_GENERIC_FOCUS = (
    "Judge coverage of the brief, internal consistency, the level of concrete and "
    "actionable detail, and overall coherence from opening to close."
)


def _build_critique_instruction(kind: str, plan_text: str, context_text: str) -> str:
    focus = _CRITIQUE_FOCUS.get(kind, _GENERIC_FOCUS)
    return (
        "You are a demanding senior creative director performing QA on an "
        "automatically generated plan. Be strict and specific.\n\n"
        f"PLAN KIND: {kind}\n\n"
        f"WHAT TO EVALUATE:\n{focus}\n\n"
        f"CONTEXT / BRIEF:\n{context_text or 'Not provided'}\n\n"
        f"PLAN UNDER REVIEW:\n{plan_text}\n\n"
        "Return a structured critique with:\n"
        "- score: 0-10 overall quality (10 = ship it, <7 = needs another pass)\n"
        "- issues: concrete problems the next revision MUST fix (empty if none)\n"
        "- suggestions: concrete improvements to apply\n"
        "- verdict: one-line judgement\n"
    )


def _plan_to_text(plan: Any) -> str:
    """Best-effort compact text rendering of a plan (dict / model / str)."""
    try:
        import json

        if hasattr(plan, "model_dump"):
            plan = plan.model_dump()
        if isinstance(plan, (dict, list)):
            return json.dumps(plan, ensure_ascii=False, indent=2, default=str)
        return str(plan)
    except Exception:
        return str(plan)


def critique_to_feedback(critique: PlanCritique) -> str:
    """Render a critique into a feedback block to inject into a regenerate prompt."""
    lines: List[str] = []
    lines.append(
        "A previous draft of this plan was reviewed and scored "
        f"{critique.score:.1f}/10. Revise it to address ALL feedback below."
    )
    if critique.verdict:
        lines.append(f"Verdict: {critique.verdict}")
    if critique.issues:
        lines.append("Issues to fix:")
        lines.extend(f"  - {i}" for i in critique.issues)
    if critique.suggestions:
        lines.append("Improvements to apply:")
        lines.extend(f"  - {s}" for s in critique.suggestions)
    lines.append(
        "Keep everything that already worked; only change what the feedback calls out."
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# The reflection loop
# ---------------------------------------------------------------------------
def reflect_and_improve(
    *,
    kind: str,
    generate: Callable[[Optional[str]], Any],
    chat_model: Any,
    context_text: str = "",
    plan_to_text: Callable[[Any], str] = _plan_to_text,
) -> Any:
    """Run a bounded, fail-safe reflection loop around ``generate``.

    Args:
        kind: Planner identifier (e.g. ``"storyboard_design"``) used both to pick
            the critique focus and to resolve per-planner config overrides.
        generate: Callable that produces a plan. Called as ``generate(feedback)``
            where ``feedback`` is ``None`` for the first pass and a feedback string
            for regenerations. Must return the plan object (dict / pydantic model).
        chat_model: The LangChain chat model used for the critique call. Must
            support ``.with_structured_output(...)``.
        context_text: Brief / requirement text shown to the critic for grounding.
        plan_to_text: Optional custom renderer converting a plan to text for the
            critic (defaults to a JSON dump).

    Returns:
        The best plan produced. Never raises for critique failures: on any error
        during critique the first-pass plan is returned and a warning is logged.
    """
    best_plan = generate(None)  # first pass — let generation errors propagate

    if not reflection_enabled(kind):
        return best_plan

    cap = max_reflect(kind)
    threshold = reflect_threshold(kind)
    if cap <= 0:
        return best_plan

    for attempt in range(1, cap + 1):
        try:
            plan_text = plan_to_text(best_plan)
            instruction = _build_critique_instruction(kind, plan_text, context_text)
            critique = chat_model.with_structured_output(PlanCritique).invoke(instruction)
        except Exception as exc:  # fail safe — never crash the planner
            print(
                f"⚠️ [reflection:{kind}] critique failed on attempt {attempt} "
                f"({type(exc).__name__}: {exc}); keeping current plan."
            )
            return best_plan

        score = getattr(critique, "score", None)
        try:
            score = float(score)
        except (TypeError, ValueError):
            score = threshold  # treat unparsable score as good enough

        print(
            f"🪞 [reflection:{kind}] attempt {attempt}/{cap} score={score:.1f} "
            f"(threshold={threshold:.1f}) issues={len(critique.issues)}"
        )

        if score >= threshold:
            break

        try:
            feedback = critique_to_feedback(critique)
            improved = generate(feedback)
            if improved is not None:
                best_plan = improved
        except Exception as exc:  # fail safe — keep the last good plan
            print(
                f"⚠️ [reflection:{kind}] regenerate failed on attempt {attempt} "
                f"({type(exc).__name__}: {exc}); keeping previous plan."
            )
            return best_plan

    return best_plan
