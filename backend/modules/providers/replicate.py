# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Replicate provider (W4 / Direction E).

The catch-all backend. Consolidates the two near-identical ``_replicate_gen``
implementations that lived in ``image_gen.py`` and ``video_gen.py`` into one
provider that:

- builds the ``input`` dict (prompt + params),
- maps unified reference/frame image keys onto model-specific keys via
  :mod:`modules.providers.keymap` (explicit ``input_key_map`` first, fuzzy
  fallback), and
- hands the create+poll to W1's :func:`modules.tools.reliability.run_replicate_prediction`
  (breaker + concurrency slot + retry + bounded poll + cooperative abort).

No new polling/retry logic lives here — that is W1's reliability layer.
"""

from __future__ import annotations

import os
from typing import Optional

from modules.infra import CircuitOpenError
from modules.tools.reliability import run_replicate_prediction
from modules.providers import keymap
from modules.providers.base import GenerationRequest, Kind, Provider


def _to_data_uri(file_path: str) -> Optional[str]:
    """Convert a local file to a data URI; pass through URLs/data URIs.

    Returns ``None`` when the path is missing so callers can skip it.
    """
    if not isinstance(file_path, str) or not file_path:
        return None
    if file_path.startswith(("data:", "http://", "https://")):
        return file_path
    if not os.path.exists(file_path):
        return None
    import base64
    import mimetypes

    mime, _ = mimetypes.guess_type(file_path)
    if not mime:
        mime = "application/octet-stream"
    with open(file_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("utf-8")
    return f"data:{mime};base64,{b64}"


class ReplicateProvider(Provider):
    """Generation via Replicate predictions (image + video + audio)."""

    name = "replicate"

    def supports(self, model: str, kind: Kind) -> bool:
        """Catch-all: claim any model not owned by a more specific provider.

        The registry consults specific providers (OpenAI/Kling/Fal) first, so
        returning True here makes Replicate the default backend, matching the old
        ``else`` branch in the dispatch chains.
        """
        return True

    # -- image --------------------------------------------------------------

    def _build_image_inputs(self, request: GenerationRequest) -> dict:
        model = request.model
        prompt = request.prompt or ""
        ref_paths = self._as_list(request.reference_images)

        # Prompt enrichment for reference-image consistency (preserved from the
        # old image_gen._replicate_gen behaviour).
        enhanced_prompt = prompt
        if ref_paths:
            enhanced_prompt = (
                f"{prompt}\n\n"
                "IMPORTANT: Use the reference image(s) provided to maintain EXACT visual consistency. "
                "The product/subject in the generated image MUST match the reference image precisely in terms of: "
                "shape, color, material, distinctive features, brand elements, and overall appearance. "
                "Do NOT modify or reimagine the product - maintain identical visual characteristics."
            )
            print("🎯 [ReplicateProvider] Improved prompt with consistency instructions")

        inputs = {"prompt": enhanced_prompt, **request.params}

        if model == "openai/gpt-image-1":
            inputs["openai_api_key"] = os.getenv("OPENAI_API_KEY")

        input_keys = keymap.get_input_schema(model)
        ref_key = keymap.resolve_reference_key(
            model, input_keys=input_keys, available_kwargs=request.params
        )

        if ref_paths and ref_key:
            valid_paths = [p for p in ref_paths if p and os.path.exists(p)]
            if valid_paths:
                if keymap.is_list_type(model, ref_key, input_keys):
                    inputs[ref_key] = [open(p, "rb") for p in valid_paths]
                else:
                    inputs[ref_key] = open(valid_paths[0], "rb")
                print(f"🖼️  [ReplicateProvider] reference image(s) -> key: {ref_key}")

        # Drop stray generic keys so they don't confuse the API (only if they
        # hold path-like values and aren't the key we selected).
        for generic in (
            "reference_image", "reference_images", "image_input",
            "input_images", "image",
        ):
            if generic in inputs and generic != ref_key:
                val = inputs[generic]
                if isinstance(val, (str, list)):
                    inputs.pop(generic, None)
        return inputs

    # -- video --------------------------------------------------------------

    def _build_video_inputs(self, request: GenerationRequest) -> dict:
        model = request.model
        inputs = {"prompt": request.prompt or "", **request.params}
        input_keys = keymap.get_input_schema(model)
        start_key, end_key = keymap.resolve_frame_keys(model, input_keys=input_keys)

        start = request.first_frame
        end = request.last_frame
        if start and os.path.exists(start) and start_key:
            inputs[start_key] = _to_data_uri(start)
        if end and os.path.exists(end) and end_key:
            inputs[end_key] = _to_data_uri(end)

        # Cleanup generic frame keys that are path-like and unused.
        for generic in (
            "first_frame", "last_frame", "start_image",
            "end_image", "image", "input_image",
        ):
            if generic in inputs and generic != start_key and generic != end_key:
                val = inputs[generic]
                if isinstance(val, str) and (
                    val.endswith(".png") or val.endswith(".jpg") or "/" in val
                ):
                    inputs.pop(generic, None)

        # Serialize any remaining local-file string/array inputs to data URIs
        # based on the schema type (preserved from video_gen).
        if input_keys:
            for key, value in list(inputs.items()):
                schema = input_keys.get(key, {})
                schema_type = schema.get("type")
                if schema_type == "string" and isinstance(value, str):
                    uri = _to_data_uri(value)
                    if uri is not None:
                        inputs[key] = uri
                elif schema_type in ("array", "list[string]") and isinstance(value, (list, tuple)):
                    inputs[key] = [
                        (_to_data_uri(item) or item) for item in value
                    ]
        return inputs

    # -- audio (tts / bgm) --------------------------------------------------

    def _build_audio_inputs(self, request: GenerationRequest) -> dict:
        # tts/bgm inputs are already assembled by the audio tool; just pass the
        # params through (prompt/text handled by caller).
        return dict(request.params)

    def generate(self, request: GenerationRequest) -> Optional[str]:
        """Create + poll a Replicate prediction; return the first output URL."""
        if request.kind == "image":
            inputs = self._build_image_inputs(request)
        elif request.kind == "video":
            inputs = self._build_video_inputs(request)
        else:  # tts / bgm
            inputs = self._build_audio_inputs(request)

        label = {
            "image": "image_gen",
            "video": "video_gen",
            "tts": "tts",
            "bgm": "bgm",
        }.get(request.kind, "gen")

        try:
            output = run_replicate_prediction(
                request.model,
                inputs,
                label=label,
                max_retries=request.max_retries,
                should_abort=request.should_abort,
            )
        except CircuitOpenError as e:
            print(f"⚠️  [ReplicateProvider] circuit open: {e}")
            return None
        if output is None:
            return None
        if isinstance(output, str):
            return output
        if isinstance(output, (list, tuple)) and len(output) > 0:
            return output[0]
        return output


__all__ = ["ReplicateProvider"]
