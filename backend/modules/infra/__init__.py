"""
Artalor v1 — shared reliability infrastructure.

This package provides the reliability primitives that generation tools and
workflow nodes build on:

- ``retry``           : exponential-backoff retry decorator/wrapper (tenacity based),
                        consuming the previously-dead ``max_retries`` config.
- ``timeout``         : bounded polling helpers so external model polling can never
                        hang forever (replaces the ``while True`` loops in the *_gen tools).
- ``ratelimit``       : per-provider concurrency semaphores + simple call budget.
- ``circuit_breaker`` : trip after repeated provider failures to fail fast.

All primitives are import-safe (no side effects on import) and thread-safe.
"""

from .retry import (
    with_retries,
    retry_call,
    RetryConfig,
)
from .timeout import (
    poll_until,
    PollTimeout,
    deadline_seconds,
)
from .ratelimit import (
    provider_slot,
    get_semaphore,
    ProviderBudgetExceeded,
    record_call,
)
from .circuit_breaker import (
    CircuitBreaker,
    CircuitOpenError,
    get_breaker,
)

__all__ = [
    "with_retries",
    "retry_call",
    "RetryConfig",
    "poll_until",
    "PollTimeout",
    "deadline_seconds",
    "provider_slot",
    "get_semaphore",
    "ProviderBudgetExceeded",
    "record_call",
    "CircuitBreaker",
    "CircuitOpenError",
    "get_breaker",
]
