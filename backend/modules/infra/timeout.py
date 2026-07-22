"""
Timeout / bounded-polling primitives.

Motivation
----------
Every generation tool polls the upstream provider with an *unbounded*
``while True: ... time.sleep(0.5)`` loop (image_gen.py, video_gen.py,
audio_gen.py). If the provider stays in ``processing`` forever the whole
workflow hangs with no recovery. :func:`poll_until` replaces those loops with a
deadline-bounded poll that raises :class:`PollTimeout` instead of hanging.
"""

from __future__ import annotations

import time
import logging
from typing import Callable, Optional, TypeVar

logger = logging.getLogger("artalor.infra.timeout")

T = TypeVar("T")

# Sensible defaults per modality (seconds). Callers should override with
# config-driven values where available.
DEFAULT_MAX_WAIT = 600.0          # 10 min hard ceiling for a single generation
DEFAULT_POLL_INTERVAL = 0.5


class PollTimeout(TimeoutError):
    """Raised when a polling loop exceeds its deadline."""

    def __init__(self, waited: float, max_wait: float, last_status: object = None):
        self.waited = waited
        self.max_wait = max_wait
        self.last_status = last_status
        super().__init__(
            f"Polling exceeded {max_wait:.0f}s deadline (waited {waited:.0f}s, "
            f"last status={last_status!r})"
        )


def deadline_seconds(max_wait: Optional[float]) -> float:
    """Normalise a possibly-None max_wait into a concrete deadline."""
    if max_wait is None or max_wait <= 0:
        return DEFAULT_MAX_WAIT
    return float(max_wait)


def poll_until(
    poll_fn: Callable[[], T],
    is_done: Callable[[T], bool],
    *,
    max_wait: Optional[float] = None,
    interval: float = DEFAULT_POLL_INTERVAL,
    is_failed: Optional[Callable[[T], bool]] = None,
    should_abort: Optional[Callable[[], bool]] = None,
    status_of: Optional[Callable[[T], object]] = None,
) -> T:
    """Poll ``poll_fn`` until ``is_done`` returns True, with a hard deadline.

    Parameters
    ----------
    poll_fn:
        Zero-arg callable returning the current state/prediction object.
    is_done:
        Predicate; when it returns True the current state is returned.
    max_wait:
        Deadline in seconds. Defaults to :data:`DEFAULT_MAX_WAIT`.
    interval:
        Sleep between polls, seconds.
    is_failed:
        Optional predicate; if it returns True a :class:`RuntimeError` is raised
        (provider reported failure/cancel).
    should_abort:
        Optional zero-arg predicate (e.g. cooperative stop-event check). When it
        returns True the poll aborts with :class:`RuntimeError`. This is what
        makes workflow *stop* actually interrupt an in-flight generation.
    status_of:
        Optional extractor for a human-readable status, used in error messages.

    Returns
    -------
    The final state object once ``is_done`` is satisfied.

    Raises
    ------
    PollTimeout:
        Deadline exceeded.
    RuntimeError:
        Provider failure (``is_failed``) or cooperative abort (``should_abort``).
    """
    limit = deadline_seconds(max_wait)
    start = time.monotonic()

    while True:
        if should_abort is not None and should_abort():
            raise RuntimeError("Polling aborted by stop request")

        state = poll_fn()

        if is_failed is not None and is_failed(state):
            status = status_of(state) if status_of else state
            raise RuntimeError(f"Provider reported failure (status={status!r})")

        if is_done(state):
            return state

        waited = time.monotonic() - start
        if waited >= limit:
            last = status_of(state) if status_of else None
            raise PollTimeout(waited=waited, max_wait=limit, last_status=last)

        time.sleep(interval)
