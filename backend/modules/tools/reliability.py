# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""
Reliability helpers for the generation tools (W1 / Direction C).

This module is the thin glue between the frozen ``modules.infra`` primitives
(retry / timeout / ratelimit / circuit_breaker) and the concrete ``*_gen.py``
tools. It exists so the three generation tools do not each re-implement the same
"breaker + concurrency slot + retry" boilerplate, and so cooperative stop is
wired consistently.

Design notes
------------
- **Import-safe**: no network / filesystem side effects at import time.
- **Provider detection** maps a model id (e.g. ``"black-forest-labs/flux"``,
  ``"kling-v2"``, ``"fal-ai/..."``, ``"dall-e-3"``) to a provider bucket used for
  concurrency + circuit breaking.
- **Cooperative stop** is file-marker based so it works uniformly across the two
  execution modes the server uses: a *subprocess* (new tasks) and an in-process
  *thread* (rerun / continue). The server sets ``ARTALOR_STOP_MARKER`` to the
  task's ``__stop_requested__`` path; :func:`make_abort_check` returns a
  zero-arg predicate that becomes truthy once that marker file appears. Passing
  it to :func:`modules.infra.poll_until` as ``should_abort`` makes an in-flight
  generation actually abort at the next poll.
- **max_retries** (previously dead config) is threaded in via the
  ``ARTALOR_MAX_RETRIES`` env var, which the server / workflow can export from
  ``global_settings.max_retries``. Callers may also pass ``max_retries``
  explicitly.
"""

from __future__ import annotations

import os
import logging
from typing import Callable, Optional, TypeVar, Tuple, Type

from modules.infra import (
    retry_call,
    RetryConfig,
    provider_slot,
    get_breaker,
    CircuitOpenError,
)
from modules.infra.retry import DEFAULT_TRANSIENT_EXC

logger = logging.getLogger("artalor.tools.reliability")

T = TypeVar("T")

# Environment variable the server exports to point tools at the per-task
# stop-marker file. Kept as a module constant so server.py and the tools agree.
STOP_MARKER_ENV = "ARTALOR_STOP_MARKER"

# Environment variable carrying the config-file ``global_settings.max_retries``.
MAX_RETRIES_ENV = "ARTALOR_MAX_RETRIES"

# Extra transient exception types beyond infra's defaults. ``requests`` raises
# ``requests.exceptions.RequestException`` on network trouble; treat those as
# transient. Imported lazily-safe (requests is already a hard dependency here).
try:  # pragma: no cover - requests is always installed in this project
    import requests as _requests

    _REQUESTS_TRANSIENT: Tuple[Type[BaseException], ...] = (
        _requests.exceptions.RequestException,
    )
except Exception:  # pragma: no cover
    _REQUESTS_TRANSIENT = ()

# The full transient set the generation tools retry on. Programming errors
# (ValueError / TypeError / KeyError) are intentionally excluded.
TRANSIENT_EXC: Tuple[Type[BaseException], ...] = DEFAULT_TRANSIENT_EXC + _REQUESTS_TRANSIENT


def detect_provider(model: Optional[str]) -> str:
    """Map a model id to a provider bucket for concurrency + circuit breaking.

    Parameters
    ----------
    model:
        The model identifier passed to a generation tool (may be ``None``).

    Returns
    -------
    One of ``"openai"``, ``"kling"``, ``"fal"``, ``"replicate"``. Unknown /
    ``None`` models default to ``"replicate"`` (the catch-all backend used by the
    tools' ``_replicate_gen`` fallback).
    """
    if not model:
        return "replicate"
    m = model.lower()
    if m.startswith("dall-e") or m.startswith("gpt"):
        return "openai"
    if m.startswith("kling") or m.startswith("kwaivgi/"):
        return "kling"
    if m.startswith("fal-ai/"):
        return "fal"
    return "replicate"


def resolve_max_retries(max_retries: Optional[int] = None) -> Optional[int]:
    """Resolve the effective ``max_retries`` for a retry policy.

    Precedence: explicit ``max_retries`` argument > ``ARTALOR_MAX_RETRIES`` env
    > ``None`` (which :meth:`RetryConfig.from_max_retries` turns into 3 attempts).
    """
    if max_retries is not None:
        return max_retries
    env_val = os.getenv(MAX_RETRIES_ENV)
    if env_val:
        try:
            return int(env_val)
        except ValueError:
            logger.warning("Invalid %s=%r; ignoring", MAX_RETRIES_ENV, env_val)
    return None


def build_retry_config(max_retries: Optional[int] = None) -> RetryConfig:
    """Build a :class:`RetryConfig` for a generation tool call.

    Consumes the previously-dead ``max_retries`` config (via argument or
    ``ARTALOR_MAX_RETRIES``) and retries only transient errors.
    """
    return RetryConfig.from_max_retries(
        resolve_max_retries(max_retries),
        retry_on=TRANSIENT_EXC,
    )


def make_abort_check(
    stop_marker: Optional[str] = None,
    should_abort: Optional[Callable[[], bool]] = None,
) -> Optional[Callable[[], bool]]:
    """Return a zero-arg predicate suitable for ``poll_until(should_abort=...)``.

    Parameters
    ----------
    stop_marker:
        Path to a stop-marker file. Defaults to ``$ARTALOR_STOP_MARKER``. When
        the file exists the returned predicate reports True.
    should_abort:
        An explicit abort predicate (e.g. a ``threading.Event().is_set``). If
        given it is OR-combined with the marker check.

    Returns
    -------
    A callable, or ``None`` when there is no abort signal to check (so callers
    can pass the result straight through without extra polling overhead).
    """
    marker = stop_marker or os.getenv(STOP_MARKER_ENV)

    if not marker and should_abort is None:
        return None

    def _check() -> bool:
        if should_abort is not None:
            try:
                if should_abort():
                    return True
            except Exception:  # pragma: no cover - defensive
                pass
        if marker:
            return os.path.exists(marker)
        return False

    return _check


class StopRequested(Exception):
    """Raised to unwind a workflow when a cooperative stop has been requested.

    The server writes the per-task ``__stop_requested__`` marker (and exports its
    path as ``$ARTALOR_STOP_MARKER``) when the user clicks Stop. Workflows call
    :func:`check_stop` at node boundaries / between per-segment iterations so the
    run aborts promptly instead of only when an in-flight Replicate poll notices
    the marker. Subprocess workflows can also just be killed by the server, but
    the in-process (rerun / continue) thread path cannot — for those this
    cooperative check is the only reliable abort, so it lives in shared code.
    """


def stop_requested(stop_marker: Optional[str] = None) -> bool:
    """Return True when a cooperative stop has been requested.

    Checks the given ``stop_marker`` path, or ``$ARTALOR_STOP_MARKER`` when not
    provided. Returns False (never raises) when there is no marker configured.
    """
    marker = stop_marker or os.getenv(STOP_MARKER_ENV)
    return bool(marker) and os.path.exists(marker)


def check_stop(stop_marker: Optional[str] = None, *, where: str = "") -> None:
    """Raise :class:`StopRequested` if a cooperative stop has been requested.

    Cheap (a single ``os.path.exists``) so it is safe to call between LangGraph
    nodes and inside per-segment generation loops.
    """
    if stop_requested(stop_marker):
        raise StopRequested(f"stop requested{(' at ' + where) if where else ''}")


def call_external(
    provider: str,
    fn: Callable[..., T],
    *args,
    max_retries: Optional[int] = None,
    count_call: bool = True,
    **kwargs,
) -> T:
    """Invoke an external provider call with the full reliability stack.

    Wraps ``fn(*args, **kwargs)`` with, in order:

    1. circuit breaker ``before_call`` (fail fast if the provider is OPEN),
    2. a per-provider concurrency slot (:func:`modules.infra.provider_slot`),
    3. retry with exponential backoff on transient errors only,

    then records success/failure on the breaker.

    Parameters
    ----------
    provider:
        Provider bucket (see :func:`detect_provider`).
    fn:
        The external create/generate callable (e.g. ``replicate.predictions.create``).
    max_retries:
        Overrides the config/env retry count for this call.
    count_call:
        Whether to count this call against the provider budget.

    Returns
    -------
    Whatever ``fn`` returns.

    Raises
    ------
    CircuitOpenError:
        The provider breaker is OPEN.
    Exception:
        The last transient error after retries are exhausted, or any
        non-transient error immediately.
    """
    breaker = get_breaker(provider)
    breaker.before_call()  # raises CircuitOpenError if OPEN
    retry_config = build_retry_config(max_retries)
    try:
        with provider_slot(provider, count_call=count_call):
            result = retry_call(fn, *args, retry_config=retry_config, **kwargs)
    except CircuitOpenError:
        raise
    except Exception:
        breaker.record_failure()
        raise
    breaker.record_success()
    return result


# Cached Replicate client configured with a hard HTTP timeout. Without an
# explicit timeout the SDK's underlying httpx client can block forever on a
# hung socket (create/get never returns), which defeats ``poll_until``'s
# ``max_wait`` deadline — observed as a TTS poll frozen at a constant
# ``cost_time`` with no further status lines. A finite connect/read/write
# timeout turns a hung connection into an exception that ``call_external``
# retries and ``poll_until`` can bound.
_REPLICATE_CLIENT = None


def _get_replicate_client():
    """Return a process-wide Replicate client with a bounded HTTP timeout."""
    global _REPLICATE_CLIENT
    if _REPLICATE_CLIENT is not None:
        return _REPLICATE_CLIENT
    import os
    import replicate
    try:
        connect_t = float(os.environ.get("ARTALOR_REPLICATE_CONNECT_TIMEOUT", "10"))
        read_t = float(os.environ.get("ARTALOR_REPLICATE_READ_TIMEOUT", "60"))
        import httpx
        timeout = httpx.Timeout(read_t, connect=connect_t)
        _REPLICATE_CLIENT = replicate.Client(timeout=timeout)
    except Exception:
        # Fall back to the default module-level client if the SDK/httpx does
        # not accept a custom timeout in this version.
        _REPLICATE_CLIENT = replicate.Client()
    return _REPLICATE_CLIENT


def run_replicate_prediction(
    model: str,
    inputs: dict,
    *,
    label: str = "gen",
    max_retries: Optional[int] = None,
    should_abort: Optional[Callable[[], bool]] = None,
    max_wait: Optional[float] = None,
    interval: float = 0.5,
):
    """Create a Replicate prediction and poll it to completion, reliably.

    Replaces the unbounded ``while True`` polling in the ``*_gen.py`` tools. The
    create call goes through :func:`call_external` (breaker + slot + retry) and
    polling uses :func:`modules.infra.poll_until` with a hard deadline and a
    cooperative ``should_abort`` check.

    Parameters
    ----------
    model:
        Replicate model id.
    inputs:
        The ``input`` dict for the prediction.
    label:
        Short tag used in log/progress output.
    max_retries:
        Overrides retry count for the create call.
    should_abort:
        Optional cooperative-stop predicate (OR-combined with the env marker).
    max_wait, interval:
        Polling deadline / interval, seconds.

    Returns
    -------
    The prediction ``output`` on success, or ``None`` when the provider reports
    ``failed``/``canceled``, the poll times out, or the call is aborted. This
    matches the tools' existing "degrade to None for a single segment" contract.

    Raises
    ------
    CircuitOpenError:
        The provider breaker is OPEN (propagated so callers can decide).
    """
    # Imported here to avoid a hard import-time dependency on replicate in this
    # helper module (keeps it import-safe / testable without the SDK).
    import time
    import replicate
    from modules.infra import poll_until, PollTimeout

    client = _get_replicate_client()

    def _create():
        return client.predictions.create(model, input=inputs)

    prediction = call_external("replicate", _create, max_retries=max_retries)

    start = time.time()
    from modules.tools.utils import ProgressIndicator

    pi = ProgressIndicator(f"[{label}] id:{prediction.id}")
    abort_check = make_abort_check(should_abort=should_abort)

    # ``prediction`` is mutated across polls; poll_fn refreshes and returns it.
    state = {"pred": prediction}

    def _poll():
        p = state["pred"]
        if p.status in ("starting", "processing"):
            state["pred"] = client.predictions.get(p.id)
        cost = time.time() - start
        pi.next_print(f"cost_time:{cost:.1f}s status:{state['pred'].status}")
        return state["pred"]

    def _done(p):
        return p.status == "succeeded"

    def _failed(p):
        return p.status in ("failed", "canceled")

    try:
        final = poll_until(
            _poll,
            _done,
            is_failed=_failed,
            should_abort=abort_check,
            status_of=lambda p: p.status,
            max_wait=max_wait,
            interval=interval,
        )
    except PollTimeout as e:
        print(f"\n⏱️  [{label}] Replicate polling timed out: {e}")
        return None
    except RuntimeError as e:
        # Provider failure (failed/canceled) or cooperative abort.
        p = state["pred"]
        err = getattr(p, "error", None)
        if err:
            print(f"\n❌ [{label}] Replicate prediction failed: {err}")
        else:
            print(f"\n❌ [{label}] Replicate generation aborted/failed: {e}")
        return None

    print()
    return final.output
