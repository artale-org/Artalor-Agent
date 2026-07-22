# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Provider abstraction package (W4 / Direction E).

Public surface:

- :class:`~modules.providers.base.Provider` / :class:`~modules.providers.base.GenerationRequest`
  — the interface + normalised request.
- :func:`~modules.providers.registry.get_registry` /
  :func:`~modules.providers.registry.resolve_provider` — model -> provider dispatch,
  replacing the ``if model.startswith(...)`` chains in the generation tools.
- :mod:`~modules.providers.keymap` — explicit unified-key -> model-key mapping
  (driven by ``models_config.json``'s per-model ``input_key_map``, with a fuzzy
  fallback for un-annotated models).

Concrete providers (:class:`ReplicateProvider`, :class:`OpenAIImagesProvider`,
:class:`FalProvider`, :class:`KlingProvider`) reuse W1's reliability layer
(``modules.tools.reliability``) for create+poll instead of re-implementing
polling/retry.

Import-safe: importing this package builds no clients and performs no I/O.
"""

from __future__ import annotations

from modules.providers.base import GenerationRequest, Kind, Provider
from modules.providers.registry import (
    ProviderRegistry,
    get_registry,
    resolve_provider,
)
from modules.providers import keymap

__all__ = [
    "Provider",
    "GenerationRequest",
    "Kind",
    "ProviderRegistry",
    "get_registry",
    "resolve_provider",
    "keymap",
]
