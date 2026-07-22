# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Centralised constants (W4 / Direction E).

Previously a handful of tuning knobs were hard-coded as *magic numbers* spread
across ``server.py``, the two ``*_workflow_langgraph.py`` graphs and the
monologue designers:

- ``range(100)`` scans that discover how many ``sub_video_<i>`` folders exist,
- ``MAX_SCRIPT_REGENS = 3`` loop cap in the ad workflow,
- ``recursion_limit = 50`` passed to LangGraph,
- the ``segment_duration_ratio`` / ``word_per_second_ratio`` pairs that convert a
  clip's duration into a spoken word-count target.

This module gathers them behind documented names. **Values are unchanged** — the
goal is to de-magic, not to re-tune. Every default here equals the literal it
replaces, so behaviour is byte-for-byte identical when call-sites switch over.

Overrides
---------
A sibling ``constants.json`` may override any of these at runtime (useful for
experiments / deployment). Missing keys fall back to the Python defaults below,
so the JSON is purely additive and the module stays import-safe even if the file
is absent or malformed.

Design notes
------------
- Import-safe: reading ``constants.json`` is attempted once, lazily-cached, and
  any error degrades silently to the hard-coded defaults.
- Ratios are exposed as tuples (immutable) to prevent accidental mutation of a
  shared default; call-sites that need a list can ``list(...)`` them.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Tuple

# ---------------------------------------------------------------------------
# Hard-coded defaults (authoritative; equal to the literals they replace)
# ---------------------------------------------------------------------------

#: Upper bound for ``range(N)`` scans that look for ``sub_video_<i>`` folders.
#: Replaces the bare ``range(100)`` in server.py (~L235), both
#: ``*_workflow_langgraph.py`` graphs and ``story_video_workflow_langgraph.py``.
SUB_VIDEO_SCAN_LIMIT: int = 100

#: Maximum number of *script regenerations* the ad workflow will attempt before
#: proceeding regardless. Replaces ``MAX_SCRIPT_REGENS = 3``.
MAX_SCRIPT_REGENS: int = 3

#: LangGraph ``recursion_limit`` for the workflow graphs. Replaces the inline
#: ``"recursion_limit": 50``. (Default LangGraph value is 25; 50 gives headroom
#: for the bounded regeneration loops.)
GRAPH_RECURSION_LIMIT: int = 50

#: (min, max) fraction of a clip's visual duration that spoken narration should
#: occupy, per designer. Replaces the ``segment_duration_ratio`` class attrs.
AD_SEGMENT_DURATION_RATIO: Tuple[float, float] = (0.6, 0.8)
STORY_SEGMENT_DURATION_RATIO: Tuple[float, float] = (0.72, 0.95)

#: (min, max) words spoken per second, used to turn a target spoken duration
#: into a word-count range. Replaces the ``word_per_second_ratio`` class attrs.
AD_WORDS_PER_SECOND_RATIO: Tuple[float, float] = (1.5, 2.0)
STORY_WORDS_PER_SECOND_RATIO: Tuple[float, float] = (1.5, 2.2)

#: Minimum enforced word count for a segment (from the story designer's
#: ``max(3, ...)`` clamp). Kept here so both designers agree.
MIN_SEGMENT_WORD_COUNT: int = 3

#: Default number of *quality-critic regenerations* per stage (W2's quality
#: loop). W2 reads this from ``workflow_config['critic']['max_regenerate']``
#: (best-effort, falling back to 2); mirrored here so the code default and the
#: config templates agree. Kept small so any loop terminates well within
#: ``GRAPH_RECURSION_LIMIT``.
CRITIC_MAX_REGENERATE: int = 2


# ---------------------------------------------------------------------------
# Optional JSON overrides
# ---------------------------------------------------------------------------

_CONSTANTS_JSON_CACHE: Dict[str, Any] | None = None


def _constants_json_path() -> str:
    """Return the absolute path to the sibling ``constants.json``."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "constants.json")


def _load_overrides() -> Dict[str, Any]:
    """Load ``constants.json`` once, caching the result.

    Any read/parse error degrades to an empty override set so callers always get
    the hard-coded defaults. Never raises.
    """
    global _CONSTANTS_JSON_CACHE
    if _CONSTANTS_JSON_CACHE is not None:
        return _CONSTANTS_JSON_CACHE
    data: Dict[str, Any] = {}
    try:
        path = _constants_json_path()
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                data = loaded
    except Exception:  # pragma: no cover - defensive, JSON is optional
        data = {}
    _CONSTANTS_JSON_CACHE = data
    return data


def get(name: str, default: Any = None) -> Any:
    """Resolve a constant by name, honouring ``constants.json`` overrides.

    Parameters
    ----------
    name:
        The constant's attribute name (e.g. ``"MAX_SCRIPT_REGENS"``).
    default:
        Returned when the name is neither overridden nor a module attribute.

    Returns
    -------
    The override value if present in ``constants.json``, else the module-level
    default, else ``default``.
    """
    overrides = _load_overrides()
    if name in overrides:
        return overrides[name]
    return globals().get(name, default)


__all__ = [
    "SUB_VIDEO_SCAN_LIMIT",
    "MAX_SCRIPT_REGENS",
    "GRAPH_RECURSION_LIMIT",
    "AD_SEGMENT_DURATION_RATIO",
    "STORY_SEGMENT_DURATION_RATIO",
    "AD_WORDS_PER_SECOND_RATIO",
    "STORY_WORDS_PER_SECOND_RATIO",
    "MIN_SEGMENT_WORD_COUNT",
    "CRITIC_MAX_REGENERATE",
    "get",
]
