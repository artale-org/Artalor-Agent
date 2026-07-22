# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""
Offline unit checks for W1 (Direction C) reliability work.

These tests use NO network / real API. They prove the three core guarantees:

1. ``poll_until`` raises :class:`PollTimeout` on a never-done poll, and aborts
   cooperatively via ``should_abort`` / the stop marker.
2. ``retry_call`` retries a transient error and eventually succeeds, but does
   NOT retry a programming error (ValueError).
3. ``running_workflows`` access in ``server`` is lock-guarded (the lock exists
   and the thread-safe helpers behave under concurrency).

Run: ``python -m pytest backend/tests/test_w1_reliability.py`` (or execute the
file directly, which runs a tiny self-check without pytest).
"""

from __future__ import annotations

import os
import sys
import time
import threading

# Ensure the backend package root is importable when run directly.
_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from modules.infra import poll_until, PollTimeout, retry_call, RetryConfig
from modules.tools.reliability import (
    detect_provider,
    make_abort_check,
    resolve_max_retries,
    build_retry_config,
)


# --------------------------------------------------------------------------- #
# 1. Bounded polling
# --------------------------------------------------------------------------- #
def test_poll_until_times_out_on_never_done():
    """A poll that never reports done must raise PollTimeout, not hang."""
    start = time.monotonic()
    raised = False
    try:
        poll_until(
            poll_fn=lambda: "processing",
            is_done=lambda s: False,
            max_wait=0.3,
            interval=0.05,
            status_of=lambda s: s,
        )
    except PollTimeout as e:
        raised = True
        assert e.max_wait == 0.3
        assert e.last_status == "processing"
    elapsed = time.monotonic() - start
    assert raised, "poll_until should have raised PollTimeout"
    assert elapsed < 2.0, "poll_until should honour the deadline promptly"


def test_poll_until_cooperative_abort():
    """should_abort True must abort the poll with RuntimeError."""
    raised = False
    try:
        poll_until(
            poll_fn=lambda: "processing",
            is_done=lambda s: False,
            max_wait=5.0,
            interval=0.05,
            should_abort=lambda: True,
        )
    except RuntimeError as e:
        raised = True
        assert "abort" in str(e).lower()
    assert raised, "poll_until should abort when should_abort() is True"


def test_make_abort_check_marker(tmp_path=None):
    """make_abort_check must report True once the stop-marker file appears."""
    import tempfile

    d = tempfile.mkdtemp()
    marker = os.path.join(d, "__stop_requested__")
    check = make_abort_check(stop_marker=marker)
    assert check is not None
    assert check() is False, "no marker yet -> not aborting"
    with open(marker, "w") as f:
        f.write("stop")
    assert check() is True, "marker present -> aborting"
    os.remove(marker)

    # No marker + no callback -> None (nothing to check).
    assert make_abort_check(stop_marker=None, should_abort=None) is None


# --------------------------------------------------------------------------- #
# 2. Retries
# --------------------------------------------------------------------------- #
def test_retry_call_retries_transient_then_succeeds():
    """A ConnectionError (transient) must be retried until success."""
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise ConnectionError("temporary blip")
        return "ok"

    cfg = RetryConfig(max_attempts=5, initial_backoff=0.01, max_backoff=0.02)
    result = retry_call(flaky, retry_config=cfg)
    assert result == "ok"
    assert calls["n"] == 3, "should have retried twice then succeeded"


def test_retry_call_does_not_retry_programming_error():
    """A ValueError (programming error) must NOT be retried."""
    calls = {"n": 0}

    def bad():
        calls["n"] += 1
        raise ValueError("bug, not transient")

    cfg = RetryConfig(max_attempts=5, initial_backoff=0.01)
    raised = False
    try:
        retry_call(bad, retry_config=cfg)
    except ValueError:
        raised = True
    assert raised
    assert calls["n"] == 1, "programming errors must not be retried"


def test_resolve_and_build_retry_config():
    """max_retries precedence: explicit arg > env > default (None -> 3 attempts)."""
    assert resolve_max_retries(2) == 2  # explicit wins

    old = os.environ.get("ARTALOR_MAX_RETRIES")
    try:
        os.environ["ARTALOR_MAX_RETRIES"] = "4"
        assert resolve_max_retries() == 4
        # max_retries=4 -> 5 attempts (retries + 1)
        assert build_retry_config().max_attempts == 5
    finally:
        if old is None:
            os.environ.pop("ARTALOR_MAX_RETRIES", None)
        else:
            os.environ["ARTALOR_MAX_RETRIES"] = old

    # No arg + no env -> default 3 attempts.
    os.environ.pop("ARTALOR_MAX_RETRIES", None)
    assert build_retry_config().max_attempts == 3


def test_detect_provider():
    assert detect_provider("dall-e-3") == "openai"
    assert detect_provider("gpt-image-1") == "openai"
    assert detect_provider("kling-v2") == "kling"
    assert detect_provider("kwaivgi/kling-v1.6-pro") == "kling"
    assert detect_provider("fal-ai/flux") == "fal"
    assert detect_provider("black-forest-labs/flux-1.1-pro") == "replicate"
    assert detect_provider(None) == "replicate"


# --------------------------------------------------------------------------- #
# 3. Thread-safe running_workflows access
# --------------------------------------------------------------------------- #
def test_running_workflows_is_lock_guarded():
    """server must expose a lock + thread-safe helpers for running_workflows."""
    import server

    assert isinstance(server.running_workflows_lock, type(threading.RLock()))
    # Helpers exist.
    for name in ("register_workflow", "get_workflow", "set_workflow_status",
                 "is_workflow_running"):
        assert hasattr(server, name), f"missing helper {name}"

    task_id = "unit-test-task"
    server.register_workflow(task_id, {"status": "running", "stop_event": None})
    assert server.is_workflow_running(task_id) is True

    # A completing worker must NOT clobber a concurrently-set 'stopped'.
    server.set_workflow_status(task_id, "stopped")
    updated = server.set_workflow_status(task_id, "completed", only_if_not="stopped")
    assert updated is False
    assert server.get_workflow(task_id)["status"] == "stopped"

    # Concurrent status writes must not corrupt the entry.
    server.set_workflow_status(task_id, "running")

    def flip(target):
        for _ in range(200):
            server.set_workflow_status(task_id, target)

    threads = [threading.Thread(target=flip, args=(s,))
               for s in ("running", "completed", "error")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # Final status is one of the valid values (never a partial/torn write).
    assert server.get_workflow(task_id)["status"] in ("running", "completed", "error")

    # Cleanup.
    with server.running_workflows_lock:
        server.running_workflows.pop(task_id, None)


def test_resolve_config_max_retries(tmp_path=None):
    """server._resolve_config_max_retries reads global_settings.max_retries."""
    import json
    import tempfile
    import server

    d = tempfile.mkdtemp()
    cfg_path = os.path.join(d, "workflow_config.json")
    with open(cfg_path, "w") as f:
        json.dump({"global_settings": {"max_retries": 7}}, f)
    assert server._resolve_config_max_retries(cfg_path) == 7
    # Missing file -> None.
    assert server._resolve_config_max_retries(os.path.join(d, "nope.json")) is None


if __name__ == "__main__":
    # Minimal runner so this works without pytest installed.
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = 0
    for fn in fns:
        fn()
        passed += 1
        print(f"PASS {fn.__name__}")
    print(f"\nAll {passed} W1 reliability checks passed.")
