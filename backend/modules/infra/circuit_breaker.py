"""
Circuit breaker — fail fast when a provider is repeatedly failing.

Motivation
----------
Without a breaker, a provider outage makes every node retry+timeout in series,
turning a fast failure into a very slow one and burning quota. A breaker trips
after N consecutive failures and short-circuits calls for a cooldown window,
then half-opens to probe recovery.
"""

from __future__ import annotations

import time
import threading
from dataclasses import dataclass, field
from typing import Dict


class CircuitOpenError(RuntimeError):
    """Raised when a call is attempted while the breaker is OPEN."""


@dataclass
class CircuitBreaker:
    """A simple thread-safe circuit breaker.

    States: CLOSED (normal) -> OPEN (failing, short-circuit) -> HALF_OPEN (probe).

    Attributes
    ----------
    name:
        Identifier, typically the provider name.
    failure_threshold:
        Consecutive failures before the breaker opens.
    cooldown:
        Seconds to stay OPEN before allowing a probe (HALF_OPEN).
    """

    name: str
    failure_threshold: int = 5
    cooldown: float = 30.0

    _state: str = field(default="CLOSED", init=False)
    _consecutive_failures: int = field(default=0, init=False)
    _opened_at: float = field(default=0.0, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    @property
    def state(self) -> str:
        return self._state

    def _allow(self) -> bool:
        now = time.monotonic()
        if self._state == "OPEN":
            if now - self._opened_at >= self.cooldown:
                self._state = "HALF_OPEN"
                return True
            return False
        return True  # CLOSED or HALF_OPEN both allow a call

    def before_call(self) -> None:
        """Check the breaker before making a call.

        Raises :class:`CircuitOpenError` if the breaker is OPEN and cooling down.
        """
        with self._lock:
            if not self._allow():
                raise CircuitOpenError(
                    f"Circuit '{self.name}' is OPEN (cooling down "
                    f"{self.cooldown:.0f}s after {self._consecutive_failures} failures)"
                )

    def record_success(self) -> None:
        with self._lock:
            self._consecutive_failures = 0
            self._state = "CLOSED"

    def record_failure(self) -> None:
        with self._lock:
            self._consecutive_failures += 1
            if self._consecutive_failures >= self.failure_threshold:
                self._state = "OPEN"
                self._opened_at = time.monotonic()


_lock = threading.Lock()
_breakers: Dict[str, CircuitBreaker] = {}


def get_breaker(
    name: str,
    *,
    failure_threshold: int = 5,
    cooldown: float = 30.0,
) -> CircuitBreaker:
    """Return the shared breaker for ``name`` (created on first use)."""
    with _lock:
        b = _breakers.get(name)
        if b is None:
            b = CircuitBreaker(
                name=name, failure_threshold=failure_threshold, cooldown=cooldown
            )
            _breakers[name] = b
        return b
