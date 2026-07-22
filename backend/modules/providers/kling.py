# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Kling provider (W4 / Direction E).

Handles Kling image + video models (``kling*`` / ``kwaivgi/*``).

The Kling code path in the tools already wires W1's reliability layer correctly:
create via :func:`modules.tools.reliability.call_external` and *bounded* polling
via :func:`modules.infra.poll_until` (with cooperative abort). Re-implementing
that here would duplicate W1's polling wiring, which is explicitly forbidden.

So this provider **delegates** to the existing tool helpers
(``image_gen._kling_gen`` / ``video_gen._kling_video_gen``) via a lazy import.
The import happens inside :meth:`generate` (not at module load) to avoid a
circular import — the tools import the provider registry, and this provider
imports the tools only when actually invoked. This is the "wrap, don't rewrite"
approach mandated by the architecture doc.
"""

from __future__ import annotations

from typing import Optional

from modules.providers.base import GenerationRequest, Kind, Provider


class KlingProvider(Provider):
    """Image/video generation via Kling, delegating to the tools' Kling path."""

    name = "kling"

    def supports(self, model: str, kind: Kind) -> bool:
        """Own ``kling*`` / ``kwaivgi/*`` models for image + video kinds."""
        if kind not in ("image", "video"):
            return False
        m = (model or "").lower()
        return m.startswith("kling") or m.startswith("kwaivgi/")

    def generate(self, request: GenerationRequest) -> Optional[str]:
        """Delegate to the tool's Kling helper (keeps W1's poll wiring intact)."""
        if request.kind == "image":
            # Lazy import to avoid a circular dependency with the tool module.
            from modules.tools.image_gen import _kling_gen

            ref = None
            refs = self._as_list(request.reference_images)
            if refs:
                ref = refs[0]  # Kling image supports a single reference image
            return _kling_gen(
                request.prompt or "",
                ref_image_path=ref,
                model=request.model,
                max_retries=request.max_retries,
                should_abort=request.should_abort,
            )
        if request.kind == "video":
            from modules.tools.video_gen import _kling_video_gen

            return _kling_video_gen(
                request.prompt or "",
                request.first_frame,
                request.last_frame,
                model=request.model,
                max_retries=request.max_retries,
                should_abort=request.should_abort,
            )
        return None


__all__ = ["KlingProvider"]
