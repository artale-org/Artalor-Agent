# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Provider abstraction (W4 / Direction E).

A :class:`Provider` encapsulates *how* to talk to one backend (Replicate,
OpenAI Images, Fal, Kling) for a given generation ``kind`` (``"image"``,
``"video"``, ``"tts"``, ``"bgm"``). It replaces the ``if model.startswith(...)``
dispatch chains that were copy-pasted into ``generate_image`` / ``generate_video``.

Boundaries
----------
- Providers **do not** re-implement polling/retry/circuit-breaking. They call
  :mod:`modules.tools.reliability` (``call_external`` / ``run_replicate_prediction``)
  which is W1's glue over the frozen ``modules.infra`` primitives.
- A provider ``generate`` returns a *URL string* (or ``None`` on graceful
  failure). Downloading/saving stays in the tool (its public contract is
  unchanged). This keeps providers thin and side-effect free apart from the one
  external call.

The registry (:mod:`modules.providers.registry`) owns the ``model -> provider``
mapping; individual providers advertise what they support via
:meth:`Provider.supports`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Union

# The generation kinds a provider may handle.
Kind = str  # one of: "image", "video", "tts", "bgm"


@dataclass
class GenerationRequest:
    """Normalised inputs for a single generation call.

    Attributes
    ----------
    model:
        The model identifier (e.g. ``"google/nano-banana-pro"``).
    kind:
        One of ``"image"`` / ``"video"`` / ``"tts"`` / ``"bgm"``.
    prompt:
        Text prompt (or narration text for tts). May be empty for some kinds.
    reference_images:
        Reference image path(s) for image generation (str or list of str).
    first_frame / last_frame:
        Start/end image paths for video generation.
    params:
        Extra model parameters (aspect ratio, duration, etc.) forwarded to the
        backend. These are the already-resolved kwargs the tool passed through.
    max_retries:
        Optional override for the retry count (threaded to reliability layer).
    should_abort:
        Optional cooperative-stop predicate (OR-combined with the env marker in
        the reliability layer).
    """

    model: str
    kind: Kind
    prompt: str = ""
    reference_images: Optional[Union[str, List[str]]] = None
    first_frame: Optional[str] = None
    last_frame: Optional[str] = None
    params: Dict[str, Any] = field(default_factory=dict)
    max_retries: Optional[int] = None
    should_abort: Optional[Callable[[], bool]] = None


class Provider(ABC):
    """Abstract generation provider.

    Concrete subclasses implement :meth:`supports` (does this provider own the
    model?) and :meth:`generate` (produce a result URL). They must reuse the
    reliability layer rather than writing their own polling loops.
    """

    #: Human-readable provider name; also the reliability "provider bucket" used
    #: for concurrency + circuit breaking (see ``modules.tools.reliability``).
    name: str = "provider"

    @abstractmethod
    def supports(self, model: str, kind: Kind) -> bool:
        """Return True if this provider can serve ``model`` for ``kind``."""
        raise NotImplementedError

    @abstractmethod
    def generate(self, request: GenerationRequest) -> Optional[str]:
        """Run one generation and return a result URL (or ``None`` on failure).

        Implementations must degrade to ``None`` for recoverable failures
        (timeout / provider error / cooperative abort / open circuit) so a single
        segment can be skipped, matching the tools' existing contract.
        """
        raise NotImplementedError

    # -- shared helpers -----------------------------------------------------

    @staticmethod
    def _as_list(paths: Optional[Union[str, List[str]]]) -> List[str]:
        """Normalise a path / list-of-paths / ``None`` into a list of paths."""
        if paths is None:
            return []
        if isinstance(paths, (list, tuple)):
            return [p for p in paths if p]
        return [paths]


__all__ = ["Provider", "GenerationRequest", "Kind"]
