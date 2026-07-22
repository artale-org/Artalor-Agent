"""
Rate limiting — per-provider concurrency control + call budget.

Motivation
----------
The project has no concurrency control on external model calls: a burst of
parallel segment generations can hammer a provider and trip 429s. This module
provides a per-provider semaphore (bounded concurrency) plus an optional call
budget so a runaway workflow cannot make unbounded paid API calls.
"""

from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from collections import defaultdict
from typing import Dict, Iterator, Optional

# Default max concurrent in-flight requests per provider. Overridable via env
# ``ARTALOR_MAX_CONCURRENCY_<PROVIDER>`` (e.g. ARTALOR_MAX_CONCURRENCY_REPLICATE).
_DEFAULT_CONCURRENCY = 4

_lock = threading.Lock()
_semaphores: Dict[str, threading.BoundedSemaphore] = {}
_call_counts: Dict[str, int] = defaultdict(int)
_call_budgets: Dict[str, Optional[int]] = {}


class ProviderBudgetExceeded(RuntimeError):
    """Raised when a provider's configured call budget is exhausted."""


def _concurrency_for(provider: str) -> int:
    env_key = f"ARTALOR_MAX_CONCURRENCY_{provider.upper()}"
    val = os.getenv(env_key)
    if val:
        try:
            return max(1, int(val))
        except ValueError:
            pass
    return _DEFAULT_CONCURRENCY


def get_semaphore(provider: str) -> threading.BoundedSemaphore:
    """Return (creating if needed) the shared semaphore for ``provider``."""
    with _lock:
        sem = _semaphores.get(provider)
        if sem is None:
            sem = threading.BoundedSemaphore(_concurrency_for(provider))
            _semaphores[provider] = sem
        return sem


def set_budget(provider: str, max_calls: Optional[int]) -> None:
    """Set a maximum number of calls allowed for ``provider`` (None = unlimited)."""
    with _lock:
        _call_budgets[provider] = max_calls


def record_call(provider: str) -> int:
    """Record one call against ``provider``; enforce budget if configured.

    Returns the running count. Raises :class:`ProviderBudgetExceeded` if the
    configured budget would be exceeded.
    """
    with _lock:
        budget = _call_budgets.get(provider)
        count = _call_counts[provider] + 1
        if budget is not None and count > budget:
            raise ProviderBudgetExceeded(
                f"Provider '{provider}' call budget ({budget}) exceeded"
            )
        _call_counts[provider] = count
        return count


def get_call_count(provider: str) -> int:
    with _lock:
        return _call_counts[provider]


@contextmanager
def provider_slot(provider: str, *, count_call: bool = True) -> Iterator[None]:
    """Context manager acquiring a concurrency slot for ``provider``.

    Example
    -------
    >>> with provider_slot("replicate"):
    ...     result = replicate.run(...)
    """
    sem = get_semaphore(provider)
    sem.acquire()
    try:
        if count_call:
            record_call(provider)
        yield
    finally:
        sem.release()
