# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Model config access + explicit unified-key mapping (W4 / Direction E).

Two responsibilities, both previously duplicated across the ``*_gen.py`` tools:

1. **Config access** — a single cached loader for ``config/models_config.json``
   and a ``model -> input schema`` lookup. Replaces the identical
   ``_get_model_input_schema`` / ``_MODELS_CONFIG_CACHE`` copies in
   ``image_gen.py`` and ``video_gen.py``.

2. **Explicit key mapping** — turns *unified* logical keys (``prompt``,
   ``reference_image``, ``first_frame``, ``last_frame``, ``text`` ...) into the
   *model-specific* input key each Replicate/Fal/Kling model actually expects.

   The old tools searched a model's description text for keywords like
   ``first_frame`` / ``reference_image`` (fuzzy, fragile). We now prefer an
   **explicit ``input_key_map``** declared per model in ``models_config.json``,
   e.g.::

       "google/nano-banana-pro": {
           "input_keys": {...},
           "input_key_map": {"reference_image": "image_input"}
       }

   When a model declares no ``input_key_map`` we fall back to the historical
   fuzzy/heuristic behaviour so **existing configs keep working unchanged**.

Import-safe: no I/O at import time; the config is read lazily on first use.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

# Logical (unified) keys the workflow uses, independent of any single model.
UNIFIED_PROMPT = "prompt"
UNIFIED_TEXT = "text"
UNIFIED_REFERENCE_IMAGE = "reference_image"
UNIFIED_FIRST_FRAME = "first_frame"
UNIFIED_LAST_FRAME = "last_frame"

# Fallback keyword sets used ONLY when a model declares no explicit
# ``input_key_map``. These mirror the fuzzy heuristics the tools used before, so
# behaviour is preserved for un-annotated models.
_REFERENCE_KEYWORDS = (
    "reference_image",
    "image_input",
    "input_image",
    "init_image",
    "control_image",
)
_FIRST_FRAME_KEYWORDS = (
    "first_frame", "first frame",
    "start_image", "start image",
    "start_frame", "start frame",
    "initial_image", "initial image",
)
_LAST_FRAME_KEYWORDS = (
    "last_frame", "last frame",
    "end_image", "end image",
    "end_frame", "end frame",
    "tail_image", "tail image",
)

# Default per-model reference-image key fallbacks (from the old inline mapping in
# image_gen._replicate_gen). Only consulted when no schema/keyword match found.
_DEFAULT_REFERENCE_KEY_BY_MODEL: Dict[str, str] = {
    "openai/gpt-image-1": "input_images",
    "google/nano-banana": "reference_images",
}


class ModelConfigStore:
    """Cached read-only accessor for ``config/models_config.json``.

    Consolidates the duplicated ``_get_model_input_schema`` loaders. The lookup
    walks the nested ``models -> category -> model_name`` structure and tolerates
    a trailing ``:version`` on the model id (falls back to the base name).
    """

    def __init__(self, config_path: Optional[str] = None) -> None:
        self._config_path = config_path
        self._cache: Optional[Dict[str, Any]] = None

    def _resolve_path(self) -> Optional[str]:
        if self._config_path and os.path.exists(self._config_path):
            return self._config_path
        # Standard path first (app runs from ``backend/``), then relative to this
        # file (``modules/providers`` -> ``../../config``).
        candidates = [
            os.path.join(os.getcwd(), "config", "models_config.json"),
            os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..", "..", "config", "models_config.json",
            ),
        ]
        for c in candidates:
            if os.path.exists(c):
                return c
        return None

    def load(self) -> Dict[str, Any]:
        """Return the parsed config dict (cached). Degrades to ``{}`` on error."""
        if self._cache is not None:
            return self._cache
        data: Dict[str, Any] = {}
        try:
            path = self._resolve_path()
            if path:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
        except Exception as e:  # pragma: no cover - defensive
            print(f"⚠️  [providers.keymap] Failed to load models_config.json: {e}")
            data = {}
        self._cache = data
        return data

    def get_model_config(self, model_name: str) -> Dict[str, Any]:
        """Return the full config block for ``model_name`` (or ``{}``)."""
        models_root = self.load().get("models", {})
        if not models_root:
            return {}
        # 1. Exact match across categories.
        for _cat, models in models_root.items():
            if isinstance(models, dict) and model_name in models:
                return models[model_name] or {}
        # 2. Retry without a trailing ``:version``.
        base_name = model_name.split(":")[0]
        if base_name != model_name:
            for _cat, models in models_root.items():
                if isinstance(models, dict) and base_name in models:
                    return models[base_name] or {}
        return {}

    def get_input_schema(self, model_name: str) -> Dict[str, Any]:
        """Return the ``input_keys`` schema for a model (or ``{}``)."""
        return self.get_model_config(model_name).get("input_keys", {}) or {}

    def get_input_key_map(self, model_name: str) -> Dict[str, str]:
        """Return the explicit ``input_key_map`` for a model (or ``{}``)."""
        return self.get_model_config(model_name).get("input_key_map", {}) or {}


# Module-level singleton store (lazy; import-safe).
_STORE = ModelConfigStore()


def get_store() -> ModelConfigStore:
    """Return the shared :class:`ModelConfigStore` singleton."""
    return _STORE


def get_input_schema(model_name: str) -> Dict[str, Any]:
    """Convenience wrapper around the shared store's :meth:`get_input_schema`."""
    return _STORE.get_input_schema(model_name)


def _fuzzy_reference_key(input_keys: Dict[str, Any]) -> Optional[str]:
    """Historical fuzzy match for a model's reference-image input key."""
    if not input_keys:
        return None
    for key, definition in input_keys.items():
        key_lower = key.lower()
        desc_lower = (definition.get("description", "") or "").lower()
        if any(kw in key_lower or kw in desc_lower for kw in _REFERENCE_KEYWORDS):
            if "num" not in key_lower and "count" not in key_lower:
                return key
    if "image" in input_keys:
        return "image"
    return None


def _fuzzy_frame_keys(input_keys: Dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    """Historical fuzzy match for (first_frame_key, last_frame_key)."""
    start_key: Optional[str] = None
    end_key: Optional[str] = None
    if input_keys:
        for key, definition in input_keys.items():
            key_lower = key.lower()
            desc_lower = (definition.get("description", "") or "").lower()
            if any(kw in key_lower or kw in desc_lower for kw in _FIRST_FRAME_KEYWORDS):
                start_key = key
                break
        if not start_key:
            for key in ("input_image", "image", "source_image"):
                if key in input_keys:
                    start_key = key
                    break
        for key, definition in input_keys.items():
            key_lower = key.lower()
            desc_lower = (definition.get("description", "") or "").lower()
            if any(kw in key_lower or kw in desc_lower for kw in _LAST_FRAME_KEYWORDS):
                end_key = key
                break
    else:
        # No schema at all: default to the unified keys and hope the API accepts.
        start_key, end_key = UNIFIED_FIRST_FRAME, UNIFIED_LAST_FRAME
    return start_key, end_key


def resolve_reference_key(
    model_name: str,
    *,
    input_keys: Optional[Dict[str, Any]] = None,
    available_kwargs: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """Resolve the model-specific key for a *reference image*.

    Precedence:

    1. Explicit ``input_key_map[reference_image]`` from models_config.
    2. Fuzzy match against the model's ``input_keys`` schema (legacy behaviour).
    3. A reference-image key already present in ``available_kwargs``.
    4. The per-model default fallback (``_DEFAULT_REFERENCE_KEY_BY_MODEL``),
       finally ``reference_image``.

    Returns ``None`` only when there is truly nothing to map onto (rare).
    """
    key_map = _STORE.get_input_key_map(model_name)
    explicit = key_map.get(UNIFIED_REFERENCE_IMAGE)
    if explicit:
        return explicit

    if input_keys is None:
        input_keys = _STORE.get_input_schema(model_name)

    fuzzy = _fuzzy_reference_key(input_keys)
    if fuzzy:
        return fuzzy

    if available_kwargs:
        for key in (
            "reference_images", "reference_image", "image_input",
            "input_images", "image",
        ):
            if key in available_kwargs and available_kwargs[key]:
                return key

    return _DEFAULT_REFERENCE_KEY_BY_MODEL.get(model_name, UNIFIED_REFERENCE_IMAGE)


def resolve_frame_keys(
    model_name: str,
    *,
    input_keys: Optional[Dict[str, Any]] = None,
) -> tuple[Optional[str], Optional[str]]:
    """Resolve model-specific (first_frame_key, last_frame_key).

    Precedence per frame:

    1. Explicit ``input_key_map[first_frame]`` / ``[last_frame]``.
    2. Fuzzy match against the schema (legacy behaviour).
    """
    key_map = _STORE.get_input_key_map(model_name)
    if input_keys is None:
        input_keys = _STORE.get_input_schema(model_name)

    fuzzy_start, fuzzy_end = _fuzzy_frame_keys(input_keys)
    start_key = key_map.get(UNIFIED_FIRST_FRAME) or fuzzy_start
    end_key = key_map.get(UNIFIED_LAST_FRAME) or fuzzy_end
    return start_key, end_key


def is_list_type(model_name: str, key: str, input_keys: Optional[Dict[str, Any]] = None) -> bool:
    """Best-effort: does ``key`` on ``model_name`` expect a list/array value?

    Uses the schema ``type`` when known, else the ``key`` shape (plural / the
    literal ``images``). Mirrors the tools' previous heuristic.
    """
    if input_keys is None:
        input_keys = _STORE.get_input_schema(model_name)
    if input_keys and key in input_keys:
        type_def = str(input_keys[key].get("type", "")).lower()
        if "list" in type_def or "array" in type_def:
            return True
    return key.endswith("s") or "images" in key


__all__ = [
    "ModelConfigStore",
    "get_store",
    "get_input_schema",
    "resolve_reference_key",
    "resolve_frame_keys",
    "is_list_type",
    "UNIFIED_PROMPT",
    "UNIFIED_TEXT",
    "UNIFIED_REFERENCE_IMAGE",
    "UNIFIED_FIRST_FRAME",
    "UNIFIED_LAST_FRAME",
]
