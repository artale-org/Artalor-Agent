# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Offline unit checks for W4 (Direction E) architecture work.

No network / real API. Proves:

1. The provider *registry* resolves representative models to the right provider
   (replicate / fal / kling / openai) for the correct kind.
2. Explicit ``input_key_map`` mapping wins over fuzzy matching, and the fuzzy
   fallback still resolves un-annotated models (backward compatible).
3. Content-hash caching in ``base_node`` returns *stale* when inputs change and a
   *hit* when identical, and is backward compatible when no ``.cachekey`` exists.
4. Central constants load with their (unchanged) defaults.

Run: ``python -m pytest backend/tests/test_w4_providers.py`` or execute directly.
"""

from __future__ import annotations

import os
import sys
import tempfile

# Ensure the backend package root is importable when run directly.
_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from modules.providers import get_registry
from modules.providers import keymap
from modules.nodes.base_node import BaseNode
import config.constants as constants


# --------------------------------------------------------------------------- #
# 1. Registry resolution
# --------------------------------------------------------------------------- #

def test_registry_resolves_expected_providers():
    """model -> provider dispatch matches the old startswith ordering."""
    r = get_registry()
    cases = [
        ("google/nano-banana-pro", "image", "replicate"),
        ("lucataco/wan-2.2-first-last-frame", "video", "replicate"),
        ("fal-ai/flux-1.1-pro", "image", "fal"),
        ("fal-ai/animate-diff", "video", "fal"),
        ("kling-v2", "image", "kling"),
        ("kwaivgi/kling-v1.6-pro", "video", "kling"),
        ("dall-e-3", "image", "openai"),
        ("gpt-image-1", "image", "openai"),
        # openai/gpt-image-1 historically ran via replicate (_replicate_gen).
        ("openai/gpt-image-1", "image", "replicate"),
        ("minimax/speech-02-hd", "tts", "replicate"),
        ("meta/musicgen", "bgm", "replicate"),
    ]
    for model, kind, expected in cases:
        got = r.resolve(model, kind).name
        assert got == expected, f"{model}/{kind}: expected {expected}, got {got}"


# --------------------------------------------------------------------------- #
# 2. Explicit key mapping + fuzzy fallback
# --------------------------------------------------------------------------- #

def test_explicit_key_map_wins():
    """input_key_map from models_config takes precedence over fuzzy matching."""
    keymap.get_store()._cache = None  # force reload of committed config
    # These are declared explicitly in models_config.json (added by W4).
    assert keymap.resolve_reference_key("google/nano-banana-pro") == "image_input"
    assert keymap.resolve_reference_key("openai/gpt-image-1") == "input_images"
    assert keymap.resolve_frame_keys("google/veo-3.1") == ("image", "last_frame")
    assert keymap.resolve_frame_keys("lucataco/wan-2.2-first-last-frame") == (
        "start_image", "end_image",
    )


def test_fuzzy_fallback_for_unmapped_model():
    """A model with no input_key_map still resolves via the schema fuzzy match."""
    keymap.get_store()._cache = None
    # seedance-2.0 has no explicit input_key_map -> fuzzy path must still work.
    start, end = keymap.resolve_frame_keys("bytedance/seedance-2.0")
    assert start is not None  # resolved from schema, not None


def test_keymap_unknown_model_defaults():
    """Unknown model with no schema falls back to a sensible reference key."""
    keymap.get_store()._cache = None
    # Not in config at all -> default fallback (reference_image or per-model map).
    assert keymap.resolve_reference_key("some/unknown-model-xyz") in (
        "reference_image", "image",
    )


# --------------------------------------------------------------------------- #
# 3. Content-hash caching
# --------------------------------------------------------------------------- #

class _CacheProbe(BaseNode):
    """Minimal concrete node to exercise the caching helpers."""

    def run(self, inputs):  # pragma: no cover - not exercised
        return None


def test_content_hash_cache_hit_and_stale():
    """Cache is a HIT for identical inputs and STALE when an input changes."""
    d = tempfile.mkdtemp()
    node = _CacheProbe("probe", d)

    # An upstream input file whose content participates in the hash.
    upstream = os.path.join(d, "upstream.txt")
    with open(upstream, "w") as f:
        f.write("v1")

    out = os.path.join(d, "output.png")
    with open(out, "wb") as f:
        f.write(b"generated")

    key1 = node.compute_cache_key(
        params={"aspect_ratio": "16:9"}, prompt="a cat",
        upstream_files=[upstream],
    )
    node.write_cache_key(out, key1)

    # Same inputs -> HIT.
    assert node.should_use_cache(out, cache_key=key1) is True

    # Change the prompt -> different key -> STALE.
    key2 = node.compute_cache_key(
        params={"aspect_ratio": "16:9"}, prompt="a dog",
        upstream_files=[upstream],
    )
    assert key2 != key1
    assert node.should_use_cache(out, cache_key=key2) is False

    # Edit the upstream file -> key changes -> STALE (dependency invalidation).
    with open(upstream, "w") as f:
        f.write("v2-edited")
    key3 = node.compute_cache_key(
        params={"aspect_ratio": "16:9"}, prompt="a cat",
        upstream_files=[upstream],
    )
    assert key3 != key1
    assert node.should_use_cache(out, cache_key=key3) is False


def test_content_hash_cache_backward_compat():
    """No cache_key or no sidecar -> old file-existence behaviour (HIT)."""
    d = tempfile.mkdtemp()
    node = _CacheProbe("probe", d)
    out = os.path.join(d, "legacy.png")
    with open(out, "wb") as f:
        f.write(b"legacy output")

    # No cache_key passed -> pure file existence.
    assert node.should_use_cache(out) is True
    # Missing file -> False regardless.
    assert node.should_use_cache(os.path.join(d, "missing.png")) is False
    # cache_key given but NO sidecar exists -> treated as HIT (legacy output).
    some_key = node.compute_cache_key(prompt="x")
    assert node.should_use_cache(out, cache_key=some_key) is True


def test_force_execute_bypasses_cache():
    """force_regenerate / _force_execute always skip cache."""
    d = tempfile.mkdtemp()
    node = _CacheProbe("probe", d)
    out = os.path.join(d, "o.png")
    with open(out, "wb") as f:
        f.write(b"x")
    key = node.compute_cache_key(prompt="x")
    node.write_cache_key(out, key)
    assert node.should_use_cache(out, force_regenerate=True, cache_key=key) is False
    node._force_execute = True
    assert node.should_use_cache(out, cache_key=key) is False


# --------------------------------------------------------------------------- #
# 4. Central constants
# --------------------------------------------------------------------------- #

def test_constants_defaults_unchanged():
    """Centralized constants equal the literals they replaced (no re-tuning)."""
    assert constants.SUB_VIDEO_SCAN_LIMIT == 100
    assert constants.MAX_SCRIPT_REGENS == 3
    assert constants.GRAPH_RECURSION_LIMIT == 50
    assert constants.AD_SEGMENT_DURATION_RATIO == (0.6, 0.8)
    assert constants.STORY_SEGMENT_DURATION_RATIO == (0.72, 0.95)
    assert constants.AD_WORDS_PER_SECOND_RATIO == (1.5, 2.0)
    assert constants.STORY_WORDS_PER_SECOND_RATIO == (1.5, 2.2)
    assert constants.MIN_SEGMENT_WORD_COUNT == 3
    assert constants.CRITIC_MAX_REGENERATE == 2
    # get() honours overrides but defaults match code.
    assert constants.get("MAX_SCRIPT_REGENS") == 3


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = 0
    for fn in fns:
        fn()
        passed += 1
        print(f"PASS {fn.__name__}")
    print(f"\nAll {passed} W4 architecture checks passed.")
