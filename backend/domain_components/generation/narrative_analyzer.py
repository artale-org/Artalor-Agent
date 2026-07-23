# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Narrative planner: segment a source article into a narrated-explainer plan.

This is the ``narrative_analysis`` planner for the narrative video workflow. It
mirrors the structure of :class:`StoryAnalyzer` /
:class:`StorySegmentedMonologueDesigner`:

* a factory (:meth:`NarrativeAnalyzer.create_node`) that returns a configured
  :class:`ChatNode` with a Pydantic ``output_structure`` and a ``custom_run``;
* input mapping + word/segment budgeting + language normalization done before
  the LLM call;
* a bounded, fail-safe reflection loop around the single LLM call (reusing
  :func:`domain_components.analysis.reflection.reflect_and_improve`).

The planner emits an ordered list of SEGMENTS, each with a faithful narration,
a ``visual_type`` (``info_card`` / ``ken_burns_image`` / ``t2v``) and either an
info-card ``spec`` (N2 schema) or an image/video ``image_prompt``. See
:func:`normalize_visual_type` and :func:`sanitize_info_card_spec` for the
deterministic, offline-testable dispatch / validation helpers.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

# Add infrastructure layer to path (mirrors the story analyzer).
sys.path.append(os.path.join(os.path.dirname(__file__), '../../modules'))
from modules.nodes.chat_node import ChatNode
from domain_components.analysis.reflection import reflect_and_improve
from domain_components.prompts.narrative_prompts import (
    NARRATIVE_ANALYSIS_TEMPLATE,
    NARRATIVE_LANGUAGE_DEFAULT,
    normalize_narration_language,
)


# ---------------------------------------------------------------------------
# Output schema
# ---------------------------------------------------------------------------
#: Valid on-screen visual strategies for a segment.
VALID_VISUAL_TYPES = ("info_card", "ken_burns_image", "t2v")

#: Valid info-card spec ``type`` values (must match modules/tools/infocard.py).
VALID_INFO_CARD_TYPES = ("title", "bullets", "table", "timeline", "stat", "quote")


class NarrativeSegment(BaseModel):
    """A single narrated segment of the explainer video.

    NOTE on the info-card fields: OpenAI strict structured output rejects
    free-form ``Dict[str, Any]`` (it requires ``additionalProperties: false`` on
    every nested object). So the LLM fills FLAT, typed fields here and Python
    assembles the actual N2 info-card spec via :func:`_flat_to_info_card_spec`.
    Rows/events are encoded as simple strings ("a | b" / "time :: label") to stay
    within strict-schema-friendly primitive list types.
    """

    segment_index: int = Field(description="0-based order of the segment")
    heading: str = Field(default="", description="Short on-screen title for the segment")
    narration: str = Field(description="Faithful, detailed narration text (spoken by the TTS voice)")
    visual_type: str = Field(
        default="info_card",
        description="One of info_card | ken_burns_image | t2v",
    )
    # --- flat info-card fields (used when visual_type == info_card) ---
    card_type: str = Field(
        default="title",
        description="Info-card kind: title | bullets | table | timeline | stat | quote",
    )
    card_title: str = Field(default="", description="Card title/heading (title/bullets/table/timeline)")
    card_subtitle: str = Field(default="", description="Optional subtitle/kicker for a title card")
    card_items: List[str] = Field(
        default_factory=list,
        description="Bullet points for a 'bullets' card (<=6 short lines)",
    )
    card_columns: List[str] = Field(
        default_factory=list,
        description="Column headers for a 'table' card",
    )
    card_rows: List[str] = Field(
        default_factory=list,
        description="Table rows for a 'table' card; each row is cells joined by ' | '",
    )
    card_events: List[str] = Field(
        default_factory=list,
        description="Timeline events for a 'timeline' card; each is 'time :: label'",
    )
    card_value: str = Field(default="", description="Big value for a 'stat' card")
    card_caption: str = Field(default="", description="Caption for a 'stat' card / attribution for a 'quote'")
    card_text: str = Field(default="", description="Quote text for a 'quote' card")
    # --- image/video prompt (used when visual_type is ken_burns_image or t2v) ---
    image_prompt: str = Field(
        default="",
        description="Image/video prompt when visual_type is ken_burns_image or t2v, with any KEY INFO/labels to show",
    )


class NarrativePlan(BaseModel):
    """Full narrative plan for the source article."""

    title: str = Field(default="", description="Concise overall video title")
    summary: str = Field(default="", description="1-2 sentence description of the video")
    language: str = Field(default=NARRATIVE_LANGUAGE_DEFAULT, description="Narration language used")
    segments: List[NarrativeSegment] = Field(description="Ordered list of narrated segments")


def _flat_to_info_card_spec(seg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Assemble an N2 info-card spec dict from a segment's FLAT card_* fields.

    Returns a spec dict suitable for :func:`sanitize_info_card_spec`, or ``None``
    if there is not enough content (caller falls back to a title card / image).
    Never raises.
    """
    try:
        ctype = str(seg.get("card_type", "") or "title").strip().lower()
        title = str(seg.get("card_title", "") or seg.get("heading", "")).strip()
        if ctype == "title":
            spec: Dict[str, Any] = {"type": "title", "title": title or "•"}
            if str(seg.get("card_subtitle", "")).strip():
                spec["subtitle"] = seg["card_subtitle"].strip()
            return spec
        if ctype == "bullets":
            items = [str(i).strip() for i in (seg.get("card_items") or []) if str(i).strip()][:6]
            if not items:
                return None
            return {"type": "bullets", "heading": title, "items": items}
        if ctype == "table":
            cols = [str(c).strip() for c in (seg.get("card_columns") or []) if str(c).strip()]
            rows = []
            for r in (seg.get("card_rows") or []):
                cells = [c.strip() for c in str(r).split("|")]
                if any(cells):
                    rows.append(cells)
            if not cols or not rows:
                return None
            return {"type": "table", "heading": title, "columns": cols, "rows": rows}
        if ctype == "timeline":
            events = []
            for e in (seg.get("card_events") or []):
                parts = str(e).split("::", 1)
                if len(parts) == 2 and (parts[0].strip() or parts[1].strip()):
                    events.append({"time": parts[0].strip(), "label": parts[1].strip()})
                elif str(e).strip():
                    events.append({"time": "", "label": str(e).strip()})
            if not events:
                return None
            return {"type": "timeline", "heading": title, "events": events}
        if ctype == "stat":
            val = str(seg.get("card_value", "")).strip()
            if not val:
                return None
            spec = {"type": "stat", "value": val}
            if str(seg.get("card_caption", "")).strip():
                spec["caption"] = seg["card_caption"].strip()
            return spec
        if ctype == "quote":
            txt = str(seg.get("card_text", "")).strip()
            if not txt:
                return None
            spec = {"type": "quote", "text": txt}
            if str(seg.get("card_caption", "")).strip():
                spec["attribution"] = seg["card_caption"].strip()
            return spec
    except Exception:
        return None
    return None


# ---------------------------------------------------------------------------
# Deterministic, offline-testable helpers (visual dispatch + spec validation)
# ---------------------------------------------------------------------------
def normalize_visual_type(raw: Optional[str], *, allow_t2v: bool = True) -> str:
    """Coerce a free-text ``visual_type`` into a valid, cost-aware strategy.

    Unknown / empty values default to ``info_card`` (the cheapest information-
    bearing visual). When ``allow_t2v`` is ``False`` a requested ``t2v`` is
    downgraded to ``ken_burns_image`` (used to enforce the global t2v cap).

    Args:
        raw: The model-provided visual type (any casing / synonym).
        allow_t2v: Whether ``t2v`` is still permitted (budget not yet exhausted).

    Returns:
        One of :data:`VALID_VISUAL_TYPES`.
    """
    val = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    synonyms = {
        "info_card": "info_card",
        "infocard": "info_card",
        "card": "info_card",
        "text_card": "info_card",
        "ken_burns_image": "ken_burns_image",
        "ken_burns": "ken_burns_image",
        "image": "ken_burns_image",
        "still": "ken_burns_image",
        "photo": "ken_burns_image",
        "t2v": "t2v",
        "text_to_video": "t2v",
        "video": "t2v",
        "motion": "t2v",
    }
    resolved = synonyms.get(val, "info_card")
    if resolved == "t2v" and not allow_t2v:
        return "ken_burns_image"
    return resolved


def sanitize_info_card_spec(spec: Any) -> Optional[Dict[str, Any]]:
    """Validate / normalize an info-card spec against the N2 schema.

    Returns a shallow-cleaned copy with a valid ``type`` and the minimal fields
    required by ``modules.tools.infocard.render_info_card``, or ``None`` when the
    spec cannot be salvaged (caller should then fall back to another visual).

    This never raises — it is a best-effort deterministic guard so a malformed
    LLM spec degrades gracefully instead of crashing the render.
    """
    if not isinstance(spec, dict):
        return None
    card = dict(spec)
    ctype = str(card.get("type", "")).strip().lower()
    if ctype not in VALID_INFO_CARD_TYPES:
        return None

    # Per-type minimal-field guards. Missing essentials -> reject (None).
    if ctype == "title":
        if not str(card.get("title", "")).strip():
            return None
    elif ctype == "bullets":
        items = card.get("items")
        if not isinstance(items, list) or not any(str(i).strip() for i in items):
            return None
        card["items"] = [str(i).strip() for i in items if str(i).strip()][:6]
    elif ctype == "table":
        cols = card.get("columns")
        rows = card.get("rows")
        if not isinstance(cols, list) or not cols:
            return None
        if not isinstance(rows, list) or not rows:
            return None
    elif ctype == "timeline":
        events = card.get("events")
        if not isinstance(events, list) or not events:
            return None
    elif ctype == "stat":
        if not str(card.get("value", "")).strip():
            return None
    elif ctype == "quote":
        if not str(card.get("text", "")).strip():
            return None
    card["type"] = ctype
    return card


def _heading_to_title_spec(heading: str, subtitle: str = "") -> Dict[str, Any]:
    """Build a minimal ``title`` info-card spec from a heading (fallback)."""
    spec: Dict[str, Any] = {"type": "title", "title": (heading or "").strip() or "•"}
    if subtitle and subtitle.strip():
        spec["subtitle"] = subtitle.strip()
    return spec


def plan_visuals(
    segments: List[Dict[str, Any]],
    *,
    max_t2v: int = 2,
) -> List[Dict[str, Any]]:
    """Normalize each segment's visual plan with cost-aware t2v capping.

    Deterministic post-processing applied to the planner output (also directly
    unit-testable without an LLM). For every segment it:

    * normalizes ``visual_type`` (see :func:`normalize_visual_type`), enforcing
      a global ``max_t2v`` cap by downgrading extra ``t2v`` requests to
      ``ken_burns_image``;
    * validates the ``info_card_spec`` for ``info_card`` segments; if invalid,
      it either synthesizes a ``title`` card from the heading (keeping the cheap
      info-card path) or downgrades to ``ken_burns_image`` when an image prompt
      exists;
    * ensures ``ken_burns_image`` / ``t2v`` segments carry a non-empty
      ``image_prompt`` (falling back to the heading/narration snippet).

    Args:
        segments: The raw segment dicts from the planner.
        max_t2v: Maximum number of ``t2v`` segments allowed for the whole video.

    Returns:
        A new list of cleaned segment dicts (input is not mutated).
    """
    out: List[Dict[str, Any]] = []
    t2v_used = 0
    for i, seg in enumerate(segments or []):
        s = dict(seg) if isinstance(seg, dict) else {}
        s.setdefault("segment_index", i)
        heading = str(s.get("heading", "")).strip()
        narration = str(s.get("narration", "")).strip()

        allow_t2v = t2v_used < max(0, int(max_t2v))
        vtype = normalize_visual_type(s.get("visual_type"), allow_t2v=allow_t2v)

        if vtype == "info_card":
            # Assemble the N2 spec from the LLM's flat card_* fields, then guard it.
            card = sanitize_info_card_spec(s.get("info_card_spec") or _flat_to_info_card_spec(s))
            if card is None:
                # Try to keep an info-card by synthesizing a title card, else
                # fall back to an image if a prompt is available.
                if heading or narration:
                    card = _heading_to_title_spec(heading, narration[:80])
                    s["info_card_spec"] = card
                elif s.get("image_prompt"):
                    vtype = "ken_burns_image"
                else:
                    card = _heading_to_title_spec(heading or "•")
                    s["info_card_spec"] = card
            else:
                s["info_card_spec"] = card

        if vtype in ("ken_burns_image", "t2v"):
            s["info_card_spec"] = None
            prompt = str(s.get("image_prompt") or "").strip()
            if not prompt:
                prompt = (heading or narration[:120] or "an abstract informative background").strip()
            s["image_prompt"] = prompt
            if vtype == "t2v":
                t2v_used += 1

        s["visual_type"] = vtype
        out.append(s)
    return out


# ---------------------------------------------------------------------------
# Planner component
# ---------------------------------------------------------------------------
class NarrativeAnalyzer:
    """Segment a source article into a faithful narrated-explainer plan."""

    INPUT_MAPPING = {
        "source_text": ["source_text", "text", "story", "content", "article"],
        "narration_language_preference": ["narration_language_preference", "language"],
        "target_duration": ["target_duration"],
        "fidelity": ["fidelity", "narrative_fidelity"],
    }

    # Narration pacing heuristics (words/second) — matched to the segmented TTS
    # designer so per-segment word budgets are consistent with spoken duration.
    words_per_second = 2.4

    @classmethod
    def create_node(
        cls,
        name: str,
        task_path: str,
        *,
        min_segments: int = 6,
        max_segments: int = 20,
        max_t2v: int = 2,
        **config,
    ) -> ChatNode:
        """Factory: build the ``narrative_analysis`` ChatNode.

        Args:
            name: Node name (used for the on-disk cache filename).
            task_path: Task directory for cache / versioning.
            min_segments / max_segments: Bounds on the number of segments (a long
                article may need many; capped to respect the recursion limit).
            max_t2v: Global cap on text-to-video segments (cost control).

        Returns:
            A configured :class:`ChatNode`.
        """
        node = ChatNode(name, task_path)
        node.prompt_template = NARRATIVE_ANALYSIS_TEMPLATE
        node.output_structure = NarrativePlan

        min_segments = max(1, int(min_segments))
        max_segments = max(min_segments, int(max_segments))
        max_t2v = max(0, int(max_t2v))

        def custom_run(inputs: dict) -> dict:
            return cls._custom_run(
                node,
                inputs,
                min_segments=min_segments,
                max_segments=max_segments,
                max_t2v=max_t2v,
            )

        node.run = custom_run
        return node

    @classmethod
    def _custom_run(
        cls,
        node: ChatNode,
        inputs: dict,
        *,
        min_segments: int,
        max_segments: int,
        max_t2v: int,
    ) -> dict:
        source_text = cls._map_input(inputs, "source_text")
        if not source_text or not str(source_text).strip():
            raise ValueError("NarrativeAnalyzer requires non-empty source text")

        target_duration = cls._map_input(inputs, "target_duration")
        try:
            target_duration = int(target_duration) if target_duration is not None else 90
        except (TypeError, ValueError):
            target_duration = 90

        normalized_language, language_instruction = normalize_narration_language(
            cls._map_input(inputs, "narration_language_preference")
        )

        # Fidelity mode controls how closely the narration follows the source.
        #  - "verbatim" (DEFAULT for narrative): read the user's script almost as
        #    written — reproduce wording closely, only clean OCR noise / trim
        #    genuinely redundant filler. Coverage should be ~near-complete, so the
        #    length is driven by the SOURCE, not by target_duration.
        #  - "condensed": a faithful-but-shorter retelling bounded by target_duration.
        fidelity = str(cls._map_input(inputs, "fidelity") or "verbatim").strip().lower()
        if fidelity not in ("verbatim", "condensed"):
            fidelity = "verbatim"

        source_clean = str(source_text).strip()
        source_len = len(source_clean)

        if fidelity == "verbatim":
            # Segment count follows the SOURCE size (~1 segment per ~160 chars),
            # so long scripts get more segments and are read in full rather than
            # squeezed into a fixed duration. Word budget is generous (a ceiling
            # only, to avoid one runaway segment) and NOT tied to target_duration.
            approx_segments = max(min_segments,
                                  min(max_segments, round(source_len / 160) or min_segments))
            min_words = 0            # no lower bound: mirror the source chunk
            max_words = 400          # generous ceiling per segment
            fidelity_directive = (
                "FIDELITY = VERBATIM. The user supplied a SCRIPT they want read. "
                "Reproduce the source's wording CLOSELY and COMPLETELY — each "
                "segment's narration should be essentially the corresponding "
                "passage of the source, only lightly edited for listenability: "
                "fix OCR noise (stray spaces, broken digits, odd line breaks), "
                "drop pure formatting/heading lines, and trim only genuinely "
                "redundant filler. Do NOT paraphrase away content, do NOT "
                "summarize, and do NOT compress to save time — aim to cover "
                "~95%+ of the source's sentences across the segments, in order."
            )
        else:
            approx_segments = max(min_segments,
                                  min(max_segments, round(target_duration / 10) or min_segments))
            per_seg_seconds = max(4.0, float(target_duration) / max(1, approx_segments))
            target_words = max(12, int(per_seg_seconds * cls.words_per_second))
            min_words = max(8, int(target_words * 0.6))
            max_words = int(target_words * 1.8)
            fidelity_directive = (
                "FIDELITY = CONDENSED. Produce a faithful but tighter retelling "
                "that fits roughly the target duration; still preserve all key "
                "facts, numbers, names and the through-line."
            )

        # Segment-count guidance passed to the prompt follows the chosen mode.
        eff_min_segments = min(max(min_segments, approx_segments - 2), max_segments)
        eff_max_segments = max_segments

        mapped_inputs = {
            "source_text": source_clean,
            "narration_language": normalized_language,
            "narration_language_instruction": language_instruction,
            "min_segments": eff_min_segments,
            "max_segments": eff_max_segments,
            "max_t2v": max_t2v,
            "max_words": max_words,
            "fidelity_directive": fidelity_directive,
        }

        plan = cls._run_with_reflection(node, mapped_inputs)

        # Deterministic post-processing: normalize visual dispatch + t2v cap.
        segments = plan.get("segments") if isinstance(plan, dict) else None
        cleaned = plan_visuals(segments or [], max_t2v=max_t2v)
        # Re-index sequentially and cap the number of segments.
        cleaned = cleaned[: max_segments]
        for i, seg in enumerate(cleaned):
            seg["segment_index"] = i

        # VERBATIM guarantee: the LLM tends to summarize even when told not to, so
        # in verbatim mode we OVERWRITE each segment's narration with the actual
        # source text, chunked deterministically to align with the LLM's segment
        # count. This guarantees ~full coverage (the user's script is read as
        # written) while still using the LLM's per-segment heading + visual choice.
        if fidelity == "verbatim":
            try:
                cleaned = cls._enforce_verbatim_narration(source_clean, cleaned, max_segments)
            except Exception as e:
                print(f"⚠️ [narrative_analysis] verbatim enforcement skipped: {e}")

        result = dict(plan) if isinstance(plan, dict) else {}
        result["segments"] = cleaned
        result.setdefault("language", normalized_language)
        result["narration_language_preference"] = normalized_language
        result["narration_language_instruction"] = language_instruction
        result["segment_count"] = len(cleaned)
        result["max_t2v"] = max_t2v
        return result

    # ------------------------------------------------------------------
    # Verbatim narration enforcement
    # ------------------------------------------------------------------
    @staticmethod
    def _clean_source_for_reading(text: str) -> str:
        """Lightly clean OCR/formatting noise from source text for narration.

        Strips C0/C1 control characters (INCLUDING NUL \\x00) that would otherwise
        flow into narration and cause TTS to mispronounce/insert silence and burn
        tofu/empty boxes into subtitles + info-cards. Newline (\\n) and tab (\\t)
        are preserved. Also removes stray internal spaces around CJK, collapses
        whitespace, and drops pure separator lines — WITHOUT dropping content words.

        Note: runs of NUL that were originally digits (e.g. a corrupted year
        "2026") cannot be recovered; they are removed cleanly rather than emitting
        tofu. Removing is strictly better than rendering broken glyphs.
        """
        import re
        text = str(text or "")
        # Strip C0 controls (\x00-\x08, \x0b, \x0c, \x0e-\x1f), DEL (\x7f) and the
        # C1 range (\x80-\x9f), while PRESERVING tab (\x09) and newline (\x0a).
        text = re.sub(
            r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]",
            "",
            text,
        )
        lines = []
        for ln in text.splitlines():
            s = ln.strip()
            if not s:
                continue
            # skip pure rule/separator lines
            if re.fullmatch(r"[-=_·•\s]{3,}", s):
                continue
            lines.append(s)
        joined = "\n".join(lines)
        # collapse spaces that OCR inserted between CJK characters
        joined = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", joined)
        joined = re.sub(r"[ \t]{2,}", " ", joined)
        return joined.strip()

    @classmethod
    def _split_sentences(cls, text: str) -> list:
        """Split cleaned source into sentence-ish units (CJK + latin aware)."""
        import re
        # split after CJK terminal punctuation or latin .!? , and on newlines
        parts = re.split(r"(?<=[。！？!?；;])\s*|\n+", text)
        return [p.strip() for p in parts if p and p.strip()]

    #: Target characters of source per verbatim segment. Smaller -> more, shorter
    #: segments (each visual holds ~15-25s) for better pacing; larger -> fewer,
    #: longer holds. ~180 CJK chars ≈ ~20-30s of speech.
    verbatim_chars_per_segment = 180

    @classmethod
    def _enforce_verbatim_narration(cls, source_text: str, segments: list, max_segments: int) -> list:
        """Overwrite each segment's narration with the corresponding source chunk.

        Splits the (cleaned) source into sentence-aligned chunks sized by
        :attr:`verbatim_chars_per_segment` (NOT by the LLM's segment count, so
        each visual holds a reasonable ~20s rather than a 60s+ monologue), in
        order, so every sentence of the source is spoken. Reuses the LLM-chosen
        heading / visual_type / info_card_spec, cycling them across chunks.
        """
        clean = cls._clean_source_for_reading(source_text)
        sents = cls._split_sentences(clean)
        if not sents:
            return segments

        # Greedily pack sentences into chunks up to ~verbatim_chars_per_segment,
        # never splitting a sentence, bounded by max_segments.
        target = max(60, int(cls.verbatim_chars_per_segment))
        chunks: list = []
        cur = ""
        for s in sents:
            if cur and len(cur) + len(s) > target:
                chunks.append(cur)
                cur = s
            else:
                cur += s
        if cur.strip():
            chunks.append(cur)
        # If we exceeded max_segments, merge tail chunks so the cap holds while
        # still covering all text.
        if len(chunks) > max_segments:
            merged = chunks[:max_segments - 1]
            merged.append("".join(chunks[max_segments - 1:]))
            chunks = merged
        chunks = [c for c in chunks if c.strip()]
        n = len(chunks)

        out = []
        # Track the visual signature (heading + info_card_spec / image_prompt)
        # already emitted so recycled specs never render an IDENTICAL visual for
        # a DIFFERENT segment. Cycling ``segments[i % len(segments)]`` below reuses
        # the LLM's visual choices when there are more verbatim chunks than
        # planner segments; without de-duplication that makes e.g. segment 8 copy
        # segment 0's info_card_spec verbatim and render a byte-identical image,
        # which looks like segment 0's visual reappearing later (or segment 8's
        # image showing up where segment 0's should be). Each segment must stay
        # visually distinct so its own narration is paired with its own visual.
        seen_sigs: set = set()
        n_segments = len(segments) if segments else 0
        for i in range(n):
            # Reuse the LLM's per-segment visual choices, cycling if there are
            # more chunks than the LLM produced.
            src_seg = segments[i % n_segments] if segments else {}
            base = dict(src_seg) if isinstance(src_seg, dict) else {}
            base["segment_index"] = i
            base["narration"] = chunks[i]           # <-- verbatim source chunk
            base.setdefault("heading", "")
            base.setdefault("visual_type", "info_card")

            # A chunk is a TRUE 1:1 match with its LLM segment only for the first
            # ``n_segments`` chunks (index i < n_segments). Beyond that the source
            # produced more verbatim chunks than the planner emitted segments, so
            # ``segments[i % n_segments]`` staples an ARBITRARY earlier segment's
            # heading / info_card_spec / image_prompt onto whatever ~180-char chunk
            # lands at index i — the on-screen heading/card then describes DIFFERENT
            # content than the narration being spoken. For these recycled chunks,
            # derive the visual from the chunk's OWN text (leading sentence -> title
            # card; image/t2v -> prompt seeded by the chunk) so the still is
            # self-consistent with its narration. The well-aligned prefix
            # (i < n_segments) is left untouched. ``_distinguish_visual`` is reused
            # because it already builds a fresh visual from the segment's narration.
            recycled = i >= n_segments
            if recycled:
                base = cls._distinguish_visual(base, i)

            # De-duplicate visuals so each segment is distinct (also catches any
            # exact-duplicate that survives — e.g. two recycled chunks whose lead
            # sentences collide, or an aligned prefix segment the LLM duplicated).
            sig = cls._visual_signature(base)
            if sig in seen_sigs:
                base = cls._distinguish_visual(base, i)
                sig = cls._visual_signature(base)
            seen_sigs.add(sig)
            out.append(base)
        return out

    @staticmethod
    def _visual_signature(seg: dict) -> str:
        """Stable signature of a segment's rendered visual (order-independent).

        Two segments with the same signature would render the SAME image, so
        this drives de-duplication. Ignores fields that do not affect the
        rendered still (narration / segment_index).
        """
        import json as _json

        try:
            spec = seg.get("info_card_spec")
            key = {
                "visual_type": seg.get("visual_type"),
                "heading": (seg.get("heading") or "").strip(),
                "info_card_spec": spec if isinstance(spec, dict) else None,
                "image_prompt": (seg.get("image_prompt") or "").strip(),
            }
            return _json.dumps(key, sort_keys=True, ensure_ascii=False)
        except Exception:
            return repr(seg.get("info_card_spec")) + repr(seg.get("image_prompt"))

    @classmethod
    def _distinguish_visual(cls, seg: dict, index: int) -> dict:
        """Make a recycled/duplicate visual distinct for segment ``index``.

        Derives a distinguishing visual from the segment's OWN narration so the
        still reflects this segment's content instead of a copied earlier one.
        Prefers a fresh ``info_card`` title built from the chunk's leading
        sentence; if that is empty, falls back to appending the (1-based) segment
        number to the existing title/subtitle so the render is unique. For
        image-based visuals, appends a short narration snippet to the prompt so
        the generated image differs per segment.
        """
        out = dict(seg)
        narration = (out.get("narration") or "").strip()
        vtype = out.get("visual_type") or "info_card"
        # Leading sentence of this segment's own narration (bounded).
        lead = ""
        try:
            sents = cls._split_sentences(narration)
            lead = (sents[0] if sents else narration).strip()
        except Exception:
            lead = narration
        lead = lead[:48].strip()

        if vtype in ("ken_burns_image", "t2v"):
            prompt = (out.get("image_prompt") or "").strip()
            snippet = lead or f"segment {index + 1}"
            out["image_prompt"] = (f"{prompt} — {snippet}" if prompt else snippet)[:300]
            return out

        # info_card: rebuild a distinct title card from this segment's content.
        spec = out.get("info_card_spec")
        if lead:
            new_spec: Dict[str, Any] = {"type": "title", "title": lead}
            heading = (out.get("heading") or "").strip()
            if heading:
                new_spec["subtitle"] = heading
            out["info_card_spec"] = new_spec
            out["heading"] = lead
        elif isinstance(spec, dict):
            new_spec = dict(spec)
            suffix = f" ({index + 1})"
            if str(new_spec.get("title", "")).strip():
                new_spec["title"] = f"{new_spec['title']}{suffix}"
            elif str(new_spec.get("subtitle", "")).strip():
                new_spec["subtitle"] = f"{new_spec['subtitle']}{suffix}"
            else:
                new_spec["title"] = f"{index + 1}"
            out["info_card_spec"] = new_spec
        else:
            out["info_card_spec"] = {"type": "title", "title": f"{index + 1}"}
        return out

    @staticmethod
    def _run_with_reflection(node: ChatNode, mapped_inputs: dict) -> dict:
        """Bounded, fail-safe reflection loop around the segmentation call."""
        structured_model = node.chat_model.with_structured_output(node.output_structure)

        def generate(feedback):
            base_prompt = node.prompt_template.format(**mapped_inputs)
            if feedback:
                base_prompt = f"{base_prompt}\n\nREVISION FEEDBACK:\n{feedback}"
            result = structured_model.invoke(base_prompt)
            return result.model_dump() if hasattr(result, "model_dump") else result

        reflect_context = (
            f"Narration language: {mapped_inputs.get('narration_language')}\n"
            f"Segments expected: {mapped_inputs.get('min_segments')}-{mapped_inputs.get('max_segments')}\n"
            f"Per-segment words: {mapped_inputs.get('min_words')}-{mapped_inputs.get('max_words')}\n"
            "Faithfulness: cover the source end to end; do not drop key facts/numbers."
        )
        return reflect_and_improve(
            kind="narrative_analysis",
            generate=generate,
            chat_model=node.chat_model,
            context_text=reflect_context,
        )

    @classmethod
    def _map_input(cls, inputs: dict, target_field: str) -> Optional[Any]:
        possible_fields = cls.INPUT_MAPPING.get(target_field, [target_field])
        for field in possible_fields:
            if field in inputs and inputs[field] not in (None, ""):
                return inputs[field]
        return None


__all__ = [
    "VALID_VISUAL_TYPES",
    "VALID_INFO_CARD_TYPES",
    "NarrativeSegment",
    "NarrativePlan",
    "normalize_visual_type",
    "sanitize_info_card_spec",
    "plan_visuals",
    "NarrativeAnalyzer",
]
