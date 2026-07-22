# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Fal provider (W4 / Direction E).

Handles ``fal-ai/...`` models for image and video via ``fal_client.subscribe``.
Consolidates the duplicated ``_fal_gen`` / ``_fal_extract_first_url`` helpers that
lived in both ``image_gen.py`` and ``video_gen.py``.

``fal_client.subscribe`` does its own server-side queueing/polling, so there is
no local poll loop to route through the reliability layer; we still bucket it as
the ``"fal"`` provider for concurrency + circuit breaking via
:func:`modules.tools.reliability.call_external`.
"""

from __future__ import annotations

import base64
import mimetypes
import os
from typing import Optional

from modules.infra import CircuitOpenError
from modules.tools.reliability import call_external
from modules.providers.base import GenerationRequest, Kind, Provider

try:  # optional dependency
    import fal_client
except Exception:  # pragma: no cover
    fal_client = None


def extract_first_url(result) -> Optional[str]:
    """Extract the first image/video URL from a Fal result payload.

    Merges the image-oriented and video-oriented extractors from the two tools.
    Tolerant of str / dict / list shapes; returns ``None`` if nothing found.
    """
    try:
        if isinstance(result, str):
            return result
        if isinstance(result, dict):
            if isinstance(result.get("images"), list) and result["images"]:
                first = result["images"][0]
                if isinstance(first, dict) and "url" in first:
                    return first["url"]
                if isinstance(first, str):
                    return first
            if isinstance(result.get("image"), dict) and "url" in result["image"]:
                return result["image"]["url"]
            if isinstance(result.get("video"), dict) and "url" in result["video"]:
                return result["video"]["url"]
            if isinstance(result.get("videos"), list) and result["videos"]:
                v0 = result["videos"][0]
                if isinstance(v0, dict) and "url" in v0:
                    return v0["url"]
                if isinstance(v0, str):
                    return v0
        if isinstance(result, list) and result:
            first = result[0]
            if isinstance(first, dict) and "url" in first:
                return first["url"]
            if isinstance(first, str):
                return first
    except Exception:
        pass
    return None


def _to_data_uri(path: str) -> Optional[str]:
    """Encode a local image path as a data URI (or ``None`` if missing)."""
    try:
        if not path or not os.path.exists(path):
            return None
        mime, _ = mimetypes.guess_type(path)
        if not mime:
            mime = "image/png"
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("utf-8")
        return f"data:{mime};base64,{b64}"
    except Exception:
        return None


class FalProvider(Provider):
    """Image/video generation via Fal (``fal-ai/...``)."""

    name = "fal"

    def supports(self, model: str, kind: Kind) -> bool:
        """Own ``fal-ai/...`` models for image + video kinds."""
        if kind not in ("image", "video"):
            return False
        return (model or "").lower().startswith("fal-ai/")

    def generate(self, request: GenerationRequest) -> Optional[str]:
        """Subscribe to a Fal model and return the first result URL."""
        if fal_client is None:
            print("⚠️ [FalProvider] fal-client not installed; add 'fal-client' to requirements.")
            return None

        arguments = {"prompt": request.prompt or "", **request.params}

        if request.kind == "image":
            data_uris = [u for u in (_to_data_uri(p) for p in self._as_list(request.reference_images)) if u]
            if len(data_uris) == 1:
                arguments["image_url"] = data_uris[0]
            elif len(data_uris) > 1:
                arguments["images"] = data_uris
        else:  # video
            start_uri = _to_data_uri(request.first_frame) if request.first_frame else None
            end_uri = _to_data_uri(request.last_frame) if request.last_frame else None
            if start_uri and end_uri:
                arguments["images"] = [start_uri, end_uri]
            elif start_uri:
                arguments["image_url"] = start_uri
            elif end_uri:
                arguments["image_url"] = end_uri

        def _on_update(update):
            try:
                if hasattr(update, "logs"):
                    for log in update.logs:
                        msg = log.get("message") if isinstance(log, dict) else None
                        if msg:
                            print(f"[fal:{request.kind}] {msg}")
            except Exception:
                pass

        def _subscribe():
            return fal_client.subscribe(
                request.model,
                arguments=arguments,
                with_logs=True,
                on_queue_update=_on_update,
            )

        try:
            result = call_external(self.name, _subscribe, max_retries=request.max_retries)
            return extract_first_url(result)
        except CircuitOpenError as e:
            print(f"⚠️  [FalProvider] circuit open: {e}")
            return None
        except Exception as e:
            print(f"❌ [FalProvider] generation failed: {e}")
            return None


__all__ = ["FalProvider", "extract_first_url"]
