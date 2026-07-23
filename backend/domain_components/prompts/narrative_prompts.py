# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Prompt templates for the narrative (explainer) video workflow.

This module is the single home for the narrative planner prompts. It mirrors
the structure of :mod:`domain_components.prompts.text_prompts` (raw ``*_BODY``
strings turned into ``ChatPromptTemplate`` via :func:`_fmt_from`) but keeps the
narrative-specific creativity/faithfulness bar isolated so it can evolve
independently from the ad / story prompts.

The core idea of the narrative workflow: the source article is broken into an
ordered list of coherent SEGMENTS. Each segment carries

* ``narration`` — a close, DETAILED retelling of that part of the source (not a
  summary — key facts, numbers and the argument must be preserved), written in
  the user-selected language;
* ``visual_type`` — one of ``info_card`` / ``ken_burns_image`` / ``t2v``;
* ``info_card_spec`` — when ``visual_type == 'info_card'``, an info-card spec
  matching the N2 ``infocard.render_info_card`` schema (``title`` / ``bullets``
  / ``table`` / ``timeline`` / ``stat`` / ``quote``);
* ``image_prompt`` — when ``visual_type == 'ken_burns_image'`` (or ``t2v``), an
  image / video prompt that DESCRIBES the key info / on-screen labels.

Everything here is import-safe (no I/O / network at import time).
"""

from __future__ import annotations

from typing import Optional, Tuple

from langchain_core.prompts import ChatPromptTemplate


# ---------------------------------------------------------------------------
# Template construction helper (kept local so this module has no cross-package
# import coupling beyond langchain_core).
# ---------------------------------------------------------------------------
def _fmt_from(body: str) -> ChatPromptTemplate:
    """Build a ``ChatPromptTemplate`` from a raw template body.

    Args:
        body: The raw template text (may contain ``{placeholders}``).

    Returns:
        A ``ChatPromptTemplate`` ready to be piped into a chat model.
    """
    return ChatPromptTemplate.from_template(body)


# ---------------------------------------------------------------------------
# Narration language handling — mirrors the story monologue designer so the
# narrative narration honors the user-selected language (default Chinese).
# ---------------------------------------------------------------------------
NARRATIVE_LANGUAGE_DEFAULT = "Chinese"

#: Map a UI / TTS language selection to a (normalized_name, instruction) pair.
_NARRATIVE_LANGUAGE_MAP = {
    "English": ("English", "Write every narration fully in English."),
    "Chinese": (
        "Simplified Chinese",
        "Write every narration fully in Simplified Chinese. Do not use English "
        "except for unavoidable proper nouns / technical terms.",
    ),
    "Chinese,Yue": (
        "Cantonese Chinese",
        "Write every narration fully in Cantonese Chinese, preferring natural "
        "Cantonese phrasing.",
    ),
    "Cantonese": (
        "Cantonese Chinese",
        "Write every narration fully in Cantonese Chinese, preferring natural "
        "Cantonese phrasing.",
    ),
    "Japanese": ("Japanese", "Write every narration fully in Japanese."),
    "Korean": ("Korean", "Write every narration fully in Korean."),
    "French": ("French", "Write every narration fully in French."),
    "Spanish": ("Spanish", "Write every narration fully in Spanish."),
    "Portuguese": ("Portuguese", "Write every narration fully in Portuguese."),
    "German": ("German", "Write every narration fully in German."),
    "Italian": ("Italian", "Write every narration fully in Italian."),
    "Russian": ("Russian", "Write every narration fully in Russian."),
    "Arabic": ("Arabic", "Write every narration fully in Arabic."),
    "Vietnamese": ("Vietnamese", "Write every narration fully in Vietnamese."),
    "Indonesian": ("Indonesian", "Write every narration fully in Indonesian."),
    "Thai": ("Thai", "Write every narration fully in Thai."),
    "Hindi": ("Hindi", "Write every narration fully in Hindi."),
}


def normalize_narration_language(language: Optional[str]) -> Tuple[str, str]:
    """Normalize a language selection into a strong narration-language instruction.

    Unlike the story workflow (which lets the model choose "the most natural
    language"), the narrative explainer must ALWAYS speak the user's language,
    defaulting to Chinese, because it is a faithful retelling of a specific
    source text.

    Args:
        language: The raw language selection (may be ``None`` / ``"Automatic"``).

    Returns:
        A ``(normalized_name, instruction)`` tuple. Unknown values are passed
        through with a generic instruction; empty / automatic values fall back
        to :data:`NARRATIVE_LANGUAGE_DEFAULT` (Chinese).
    """
    if not language or str(language).strip() in {"", "None", "Not provided", "Automatic"}:
        language = NARRATIVE_LANGUAGE_DEFAULT
    normalized = str(language).strip()
    if normalized in _NARRATIVE_LANGUAGE_MAP:
        return _NARRATIVE_LANGUAGE_MAP[normalized]
    return normalized, f"Write every narration fully in {normalized}."


# ---------------------------------------------------------------------------
# Narrative analysis / segmentation template.
# ---------------------------------------------------------------------------
NARRATIVE_ANALYSIS_TEMPLATE_BODY = """
You are a meticulous explainer-video editor and factual narrator. You are given
a long SOURCE TEXT (an article, an event analysis, or a technical write-up).
Your job is to turn it into a NARRATED EXPLAINER VIDEO plan: an ordered list of
coherent SEGMENTS that, read aloud back-to-back, faithfully and completely
retell the source — this is a RETELLING, NOT an advertisement and NOT a terse
summary. Preserve the facts, the numbers, the names and the argument.

{fidelity_directive}

NARRATION LANGUAGE
- Target narration language: {narration_language}
- Language instruction: {narration_language_instruction}
- Every ``narration`` field MUST be written fully in the target language. On-card
  text (info_card_spec) SHOULD also be in the target language where it is prose;
  keep proper nouns / code identifiers verbatim.

SOURCE TEXT (may contain OCR artifacts — stray spaces, garbled or missing
digits, odd line breaks. Tolerate them: reconstruct the intended meaning, and
where a number is clearly corrupted, describe it qualitatively rather than
inventing a precise wrong figure):
---
{source_text}
---

PLANNING RULES
1. Break the source into {min_segments}-{max_segments} SEGMENTS that follow the
   source's own order and structure (respect its chapters / acts / sections /
   appendices). Each segment covers one coherent idea, beat, or section. Use as
   many segments as the source needs so nothing is dropped.
2. Faithfulness bar: the narration across all segments must cover the source
   END TO END. Do NOT drop facts, figures, entities, causes/effects, or the
   through-line. Follow the source's actual sentences and wording; connect them
   for listenability but do not paraphrase content away or add unsupported claims.
3. Length: each segment's narration should mirror the length of the source
   passage it covers (roughly up to {max_words} spoken words per segment as a
   ceiling only — do NOT compress below what the source says to save time).
   A long, information-dense section deserves its own longer segment or should
   be split into several segments, never squeezed.
4. For EACH segment decide a ``visual_type`` using this heuristic:
   - ``info_card``  -> chapter/section titles, definitions, key data points,
     comparisons, enumerations, timelines, pulled quotes, statistics. PREFER
     THIS whenever the segment conveys structured or numeric information.
   - ``ken_burns_image`` -> scenes, concepts, people, places, atmosphere, or a
     visual metaphor where a single evocative still (gently panned/zoomed) fits.
   - ``t2v`` -> RESERVE for a FEW (at most {max_t2v}) genuinely dynamic,
     high-value moments where real motion adds meaning. Default to NOT using it.
5. Cost control: the plan should be dominated by ``info_card`` and
   ``ken_burns_image``. Use ``t2v`` sparingly.

FOR EACH SEGMENT PROVIDE
- ``segment_index``: 0-based order.
- ``heading``: a short on-screen-friendly title for this segment (target language).
- ``narration``: the faithful, detailed narration text for this segment, in the
  target language. This is what the TTS voice will speak.
- ``visual_type``: one of info_card | ken_burns_image | t2v.
- When visual_type is ``info_card``, fill the FLAT card fields below (leave the
  others empty). Choose ``card_type`` by the segment's information:
  a comparison -> ``table``; a sequence of dated events -> ``timeline``; a single
  headline number -> ``stat``; a section opener/definition -> ``title``; a list
  of points -> ``bullets``; a memorable line -> ``quote``.
    * ``card_type``: title | bullets | table | timeline | stat | quote
    * ``card_title``: the card title/heading (title/bullets/table/timeline)
    * ``card_subtitle``: optional subtitle for a title card
    * ``card_items``: bullet lines for a bullets card (<= 6 short lines)
    * ``card_columns``: column headers for a table card (e.g. ["", "OpenAI", "Anthropic"])
    * ``card_rows``: table rows; EACH row is one string with cells joined by " | "
      (e.g. "历史 Blob 跨轮 | 丢弃 | 保留")
    * ``card_events``: timeline events; EACH is one string "time :: label"
      (e.g. "2026年2月 :: Anthropic 公开指控三家公司")
    * ``card_value`` / ``card_caption``: the big number + caption for a stat card
    * ``card_text`` / ``card_caption``: the quote text + attribution for a quote card
  Keep on-screen text concise and legible. Use the target language for prose;
  keep proper nouns / technical terms as-is.
- ``image_prompt``: REQUIRED when visual_type is ken_burns_image or t2v (else
  empty). A vivid, concrete visual description in ENGLISH suitable for an image /
  video generator. When the segment carries key info, describe on-screen
  LABELS / captions to include so the visual still conveys information.

GLOBAL FIELDS
- ``title``: a concise overall video title (target language).
- ``summary``: 1-2 sentence description of what the video explains (target language).
- ``language``: the narration language you used.

Return STRICTLY the structured schema requested. Order segments by
``segment_index`` ascending.
""".strip()

#: Narrative analysis / segmentation template (expects the variables above).
NARRATIVE_ANALYSIS_TEMPLATE = _fmt_from(NARRATIVE_ANALYSIS_TEMPLATE_BODY)


# ---------------------------------------------------------------------------
# Per-segment IMAGE BRIEF template.
# Turns one segment's (verbatim) narration into a rich, information-dense
# infographic-style image-generation prompt for gpt-image-2 — with an explicit
# layout and the segment's KEY INFORMATION (facts, numbers, entities,
# comparisons) rendered ON the image as labels / callouts / mini-tables.
# ---------------------------------------------------------------------------
NARRATIVE_IMAGE_BRIEF_TEMPLATE_BODY = """
You are an information-design director creating ONE still frame for an explainer
video. Turn the SEGMENT TEXT below into a single, detailed image-generation
prompt for a state-of-the-art model (gpt-image-2) that renders crisp on-image
text. The frame must VISUALLY CONVEY THE SEGMENT'S KEY INFORMATION, not just set
a mood.

VIDEO TITLE: {video_title}
SEGMENT HEADING: {heading}
SEGMENT TEXT (the narration being spoken over this frame):
---
{segment_text}
---
ON-IMAGE TEXT LANGUAGE: {caption_language}

Do this:
1. Extract the segment's key information: the core point, key entities/names,
   any numbers/dates/quantities, and any relationship (comparison, cause->effect,
   sequence, part-of-whole).
2. Choose the clearest LAYOUT for that information, e.g.:
   - a titled diagram with labeled parts / arrows for a process or mechanism;
   - a two-column comparison or a small table for "A vs B" or structured data;
   - a labeled timeline for a sequence of dated events;
   - big-number callouts for key statistics;
   - a central subject with annotated call-out labels for a concept.
3. Write ONE image prompt (English design language is fine, but any TEXT that
   should appear ON the image must be written in {caption_language} and quoted
   exactly) that specifies: the layout, the concrete visual elements, and the
   exact on-image text/labels/numbers to render (a title, 2-5 short labels or a
   compact table, callout figures). Keep on-image text short and legible.
4. Style: modern, clean infographic; dark background with a cohesive accent
   color; high contrast; 16:9; professional explainer aesthetic; no clutter.

Return ONLY the final image prompt as a single paragraph (no preamble, no lists).
""".strip()


def build_image_brief_template() -> ChatPromptTemplate:
    """Build the per-segment image-brief prompt (expects video_title, heading,
    segment_text, caption_language)."""
    return _fmt_from(NARRATIVE_IMAGE_BRIEF_TEMPLATE_BODY)


#: Ready-to-use per-segment image-brief template.
NARRATIVE_IMAGE_BRIEF_TEMPLATE = build_image_brief_template()


# ---------------------------------------------------------------------------
# Optional refinement template — re-language / re-detail a single segment's
# narration if needed (kept for parity with the story translation template;
# used fail-safe by the analyzer when narration drifts off-language).
# ---------------------------------------------------------------------------
NARRATIVE_NARRATION_REWRITE_TEMPLATE_BODY = """
You are refining one segment of an explainer-video narration.

Target language: {narration_language}
Instruction: {narration_language_instruction}

Rewrite the following narration fully in the target language. Keep ALL facts,
numbers, names and the argument intact — this is a faithful retelling, not a
summary. Keep it natural to speak aloud. Return only the rewritten narration.

Narration to rewrite:
{narration}
""".strip()

NARRATIVE_NARRATION_REWRITE_TEMPLATE = _fmt_from(NARRATIVE_NARRATION_REWRITE_TEMPLATE_BODY)


__all__ = [
    "NARRATIVE_LANGUAGE_DEFAULT",
    "normalize_narration_language",
    "NARRATIVE_ANALYSIS_TEMPLATE_BODY",
    "NARRATIVE_ANALYSIS_TEMPLATE",
    "NARRATIVE_IMAGE_BRIEF_TEMPLATE_BODY",
    "NARRATIVE_IMAGE_BRIEF_TEMPLATE",
    "build_image_brief_template",
    "NARRATIVE_NARRATION_REWRITE_TEMPLATE_BODY",
    "NARRATIVE_NARRATION_REWRITE_TEMPLATE",
]
