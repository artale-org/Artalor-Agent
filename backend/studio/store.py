"""Task-scoped persistence for the additive Studio overlay."""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator


_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


class StudioError(Exception):
    """An expected API error which is safe to expose to clients."""

    def __init__(self, message: str, status: int = 400, code: str = "bad_request", **details: Any):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            error["details"] = self.details
        return {"error": error}


def resolve_task_root(task_data_root: str | os.PathLike[str], task_id: str) -> Path:
    """Validate a task id and resolve an existing contained task directory."""
    if not isinstance(task_id, str) or not _TASK_ID_RE.fullmatch(task_id):
        raise StudioError("Invalid task id", 400, "invalid_task_id")

    root = Path(task_data_root).resolve()
    candidate = (root / task_id).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        raise StudioError("Invalid task id", 400, "invalid_task_id") from None
    if not candidate.is_dir():
        raise StudioError("Project not found", 404, "project_not_found")
    return candidate


def _lock_for(task_root: Path) -> threading.RLock:
    key = os.fspath(task_root)
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


@contextmanager
def task_lock(task_root: Path) -> Iterator[None]:
    with _lock_for(task_root):
        yield


def empty_overlay() -> dict[str, Any]:
    return {"schemaVersion": 1, "revision": 0, "operations": [], "requests": {}}


def read_overlay(task_root: Path) -> dict[str, Any]:
    """Read an overlay without creating Studio files or directories."""
    path = task_root / ".studio" / "studio.json"
    if not path.exists():
        return empty_overlay()
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise StudioError("Studio data could not be read", 500, "studio_data_invalid") from exc
    if not isinstance(value, dict):
        raise StudioError("Studio data could not be read", 500, "studio_data_invalid")
    value.setdefault("schemaVersion", 1)
    value.setdefault("revision", 0)
    value.setdefault("operations", [])
    value.setdefault("requests", {})
    if not isinstance(value["revision"], int) or value["revision"] < 0:
        raise StudioError("Studio data could not be read", 500, "studio_data_invalid")
    if not isinstance(value["operations"], list) or not isinstance(value["requests"], dict):
        raise StudioError("Studio data could not be read", 500, "studio_data_invalid")
    return value


def write_overlay(task_root: Path, overlay: dict[str, Any]) -> None:
    """Atomically replace only ``.studio/studio.json`` for a task."""
    studio_dir = task_root / ".studio"
    studio_dir.mkdir(mode=0o700, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".studio-", suffix=".tmp", dir=studio_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(overlay, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, studio_dir / "studio.json")
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def load_snapshot(
    task_root: Path,
    task_id: str,
    importer: Callable[[Path, str], dict[str, Any]],
    replay: Callable[[dict[str, Any], list[dict[str, Any]]], dict[str, Any]],
    overlay: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Import legacy state, then replay the additive Studio operation log."""
    source = importer(task_root, task_id)
    if not isinstance(source, dict):
        raise StudioError("Project could not be imported", 500, "import_failed")
    document = overlay if overlay is not None else read_overlay(task_root)
    snapshot = replay(copy.deepcopy(source), document["operations"])
    snapshot["revision"] = document["revision"]
    snapshot.setdefault("schemaVersion", 2)
    snapshot.setdefault("editOperations", [])
    snapshot.setdefault("agentRuns", [])
    snapshot.setdefault("activity", [])
    return snapshot
