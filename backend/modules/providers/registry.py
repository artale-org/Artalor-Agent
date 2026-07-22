# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Provider registry (W4 / Direction E).

Maps a ``(model, kind)`` pair to the :class:`~modules.providers.base.Provider`
that should serve it, replacing the ``if model.startswith(...)`` dispatch chains
that were duplicated in ``generate_image`` / ``generate_video``.

Resolution order (first match wins)
-----------------------------------
1. :class:`OpenAIImagesProvider` — ``dall-e*`` / ``gpt*`` images.
2. :class:`KlingProvider` — ``kling*`` / ``kwaivgi/*`` images + video.
3. :class:`FalProvider` — ``fal-ai/...`` images + video.
4. :class:`ReplicateProvider` — catch-all (always ``supports`` True).

This ordering is deliberately identical to the tools' old branch order so the
routing decision is unchanged; only the dispatch mechanism moved.

Import-safe: constructing the providers has no side effects, and the singleton
is built lazily on first :func:`get_registry` call.
"""

from __future__ import annotations

from typing import List, Optional

from modules.providers.base import GenerationRequest, Kind, Provider
from modules.providers.openai_images import OpenAIImagesProvider
from modules.providers.kling import KlingProvider
from modules.providers.fal import FalProvider
from modules.providers.replicate import ReplicateProvider


class ProviderRegistry:
    """Ordered collection of providers with first-match dispatch."""

    def __init__(self, providers: Optional[List[Provider]] = None) -> None:
        # Order matters: specific providers first, catch-all (replicate) last.
        self._providers: List[Provider] = providers or [
            OpenAIImagesProvider(),
            KlingProvider(),
            FalProvider(),
            ReplicateProvider(),
        ]

    def resolve(self, model: str, kind: Kind) -> Provider:
        """Return the first provider that supports ``(model, kind)``.

        The catch-all :class:`ReplicateProvider` guarantees a match, so this
        never raises for a valid ``kind``.
        """
        for provider in self._providers:
            try:
                if provider.supports(model, kind):
                    return provider
            except Exception:  # pragma: no cover - defensive
                continue
        # Should be unreachable given the catch-all, but be explicit.
        return self._providers[-1]

    def generate(self, request: GenerationRequest) -> Optional[str]:
        """Resolve the provider for ``request`` and run it."""
        provider = self.resolve(request.model, request.kind)
        return provider.generate(request)


# Lazy singleton.
_REGISTRY: Optional[ProviderRegistry] = None


def get_registry() -> ProviderRegistry:
    """Return the shared :class:`ProviderRegistry` singleton."""
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = ProviderRegistry()
    return _REGISTRY


def resolve_provider(model: str, kind: Kind) -> Provider:
    """Convenience: resolve a provider from the shared registry."""
    return get_registry().resolve(model, kind)


__all__ = ["ProviderRegistry", "get_registry", "resolve_provider"]
