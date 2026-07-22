"""
Retry primitives — exponential backoff for flaky external model calls.

Motivation
----------
The workflow config declares ``global_settings.max_retries: 3`` but NO code
ever consumed it (dead config). This module makes it real: workflow tools call
:func:`retry_call` / decorate with :func:`with_retries`, and the effective
attempt count is driven by config where available.

Design
------
- Retries only *transient* errors (network, 429/5xx, timeouts). By default a
  ``ValueError``/``TypeError`` (programming errors) is NOT retried.
- Exponential backoff with jitter, capped.
- Zero import side effects; safe to import from any node/tool.
"""

from __future__ import annotations

import logging
import functools
from dataclasses import dataclass
from typing import Callable, Iterable, Optional, Tuple, Type, TypeVar, Any

from tenacity import (
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
    before_sleep_log,
    RetryError,
)

logger = logging.getLogger("artalor.infra.retry")

T = TypeVar("T")

# Exceptions that are considered transient and therefore worth retrying.
# Tools may pass a narrower/wider tuple via RetryConfig.retry_on.
DEFAULT_TRANSIENT_EXC: Tuple[Type[BaseException], ...] = (
    ConnectionError,
    TimeoutError,
    OSError,
)


@dataclass
class RetryConfig:
    """Configuration for a retry policy.

    Attributes
    ----------
    max_attempts:
        Total number of attempts (1 == no retry). Typically sourced from
        ``global_settings.max_retries`` + 1.
    initial_backoff:
        First backoff wait in seconds.
    max_backoff:
        Upper bound on any single backoff wait, seconds.
    retry_on:
        Exception types treated as transient. Defaults to
        :data:`DEFAULT_TRANSIENT_EXC`.
    """

    max_attempts: int = 3
    initial_backoff: float = 1.0
    max_backoff: float = 30.0
    retry_on: Tuple[Type[BaseException], ...] = DEFAULT_TRANSIENT_EXC

    @classmethod
    def from_max_retries(cls, max_retries: Optional[int], **kwargs: Any) -> "RetryConfig":
        """Build a config from the config-file ``max_retries`` value.

        ``max_retries`` counts *retries*, so ``max_attempts = max_retries + 1``.
        Falls back to 3 attempts if ``max_retries`` is None.
        """
        attempts = (int(max_retries) + 1) if max_retries is not None else 3
        return cls(max_attempts=max(1, attempts), **kwargs)


def _build_retrying(cfg: RetryConfig) -> Retrying:
    return Retrying(
        stop=stop_after_attempt(cfg.max_attempts),
        wait=wait_exponential_jitter(initial=cfg.initial_backoff, max=cfg.max_backoff),
        retry=retry_if_exception_type(tuple(cfg.retry_on)),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )


def retry_call(
    fn: Callable[..., T],
    *args: Any,
    retry_config: Optional[RetryConfig] = None,
    **kwargs: Any,
) -> T:
    """Call ``fn(*args, **kwargs)`` with retries.

    Parameters
    ----------
    fn:
        The callable to invoke.
    retry_config:
        Retry policy. Defaults to :class:`RetryConfig` (3 attempts).

    Returns
    -------
    Whatever ``fn`` returns.

    Raises
    ------
    The last exception raised by ``fn`` once attempts are exhausted (reraised,
    not wrapped in :class:`~tenacity.RetryError`).
    """
    cfg = retry_config or RetryConfig()
    retrying = _build_retrying(cfg)
    try:
        return retrying(fn, *args, **kwargs)
    except RetryError as e:  # pragma: no cover - reraise=True should prevent this
        raise e.last_attempt.exception() if e.last_attempt else e


def with_retries(
    retry_config: Optional[RetryConfig] = None,
    *,
    max_attempts: Optional[int] = None,
    retry_on: Optional[Iterable[Type[BaseException]]] = None,
) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """Decorator form of :func:`retry_call`.

    Example
    -------
    >>> @with_retries(max_attempts=4)
    ... def call_model(...):
    ...     ...
    """

    def _decorator(fn: Callable[..., T]) -> Callable[..., T]:
        cfg = retry_config or RetryConfig()
        if max_attempts is not None:
            cfg.max_attempts = max_attempts
        if retry_on is not None:
            cfg.retry_on = tuple(retry_on)

        @functools.wraps(fn)
        def _wrapped(*args: Any, **kwargs: Any) -> T:
            return retry_call(fn, *args, retry_config=cfg, **kwargs)

        return _wrapped

    return _decorator
