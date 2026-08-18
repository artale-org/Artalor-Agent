"""Flask Blueprint exposing the revisioned Studio project API."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest

from .commands import normalize_command, replay_operations, utc_now
from .store import StudioError, load_snapshot, read_overlay, resolve_task_root, task_lock, write_overlay

_LOG = logging.getLogger(__name__)


def _import_project(task_root: Path, task_id: str) -> dict[str, Any]:
    """Keep the W1 importer dependency isolated behind its frozen interface."""
    from .importer import import_project

    return import_project(task_root, task_id)


def _fingerprint(command: dict[str, Any]) -> str:
    encoded = json.dumps(command, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def create_studio_blueprint(task_data_root: str) -> Blueprint:
    blueprint = Blueprint("studio", __name__, url_prefix="/api/studio")

    @blueprint.errorhandler(StudioError)
    def handle_studio_error(exc: StudioError):
        return jsonify(exc.as_dict()), exc.status

    @blueprint.errorhandler(BadRequest)
    def handle_bad_json(_exc: BadRequest):
        return jsonify(StudioError("Request body must be valid JSON").as_dict()), 400

    @blueprint.errorhandler(Exception)
    def handle_unexpected_error(exc: Exception):
        _LOG.exception("Unexpected Studio API failure")
        return jsonify(StudioError("Studio request failed", 500, "internal_error").as_dict()), 500

    @blueprint.get("/projects/<task_id>/snapshot")
    def get_snapshot(task_id: str):
        task_root = resolve_task_root(task_data_root, task_id)
        with task_lock(task_root):
            overlay = read_overlay(task_root)
            snapshot = load_snapshot(task_root, task_id, _import_project, replay_operations, overlay)
        return jsonify(snapshot)

    @blueprint.post("/projects/<task_id>/commands")
    def post_command(task_id: str):
        task_root = resolve_task_root(task_data_root, task_id)
        body = request.get_json(force=False, silent=False)
        if not isinstance(body, dict):
            raise StudioError("Request body must be a JSON object")
        request_id = body.get("requestId")
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 200:
            raise StudioError("requestId must be a non-empty string of at most 200 characters")
        expected_revision = body.get("expectedRevision")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise StudioError("expectedRevision must be a non-negative integer")
        command = body.get("command")
        if not isinstance(command, dict):
            raise StudioError("command must be an object")
        command_fingerprint = _fingerprint(command)

        with task_lock(task_root):
            overlay = read_overlay(task_root)
            prior = overlay["requests"].get(request_id)
            if prior is not None:
                if prior.get("fingerprint") != command_fingerprint:
                    raise StudioError(
                        "requestId was already used for a different command",
                        409,
                        "request_id_conflict",
                    )
                snapshot = load_snapshot(task_root, task_id, _import_project, replay_operations, overlay)
                operation = next(
                    (item for item in overlay["operations"] if item.get("id") == prior.get("operationId")),
                    None,
                )
                if operation is None:
                    raise StudioError("Studio data could not be read", 500, "studio_data_invalid")
                return jsonify({"revision": overlay["revision"], "operation": operation, "snapshot": snapshot})

            if expected_revision != overlay["revision"]:
                raise StudioError(
                    "Project revision does not match expectedRevision",
                    409,
                    "revision_conflict",
                    expectedRevision=expected_revision,
                    currentRevision=overlay["revision"],
                )

            snapshot = load_snapshot(task_root, task_id, _import_project, replay_operations, overlay)
            normalized = normalize_command(snapshot, command)
            if normalized["type"] == "canvas.layout.reset":
                baseline = _import_project(task_root, task_id)
                normalized["payload"] = {
                    "nodes": baseline.get("canvas", {}).get("nodes", []),
                    "viewport": baseline.get("canvas", {}).get("viewport", {"x": 0, "y": 0, "zoom": 1}),
                }

            revision = overlay["revision"] + 1
            operation = {
                "id": f"operation-{uuid.uuid4().hex}",
                "requestId": request_id,
                "revision": revision,
                "type": normalized["type"],
                "payload": normalized["payload"],
                "createdAt": utc_now(),
            }
            overlay["operations"].append(operation)
            overlay["requests"][request_id] = {
                "fingerprint": command_fingerprint,
                "operationId": operation["id"],
            }
            overlay["revision"] = revision
            try:
                write_overlay(task_root, overlay)
            except OSError as exc:
                _LOG.exception("Could not persist Studio command for %s", task_id)
                raise StudioError("Studio command could not be persisted", 500, "persistence_failed") from exc
            updated = load_snapshot(task_root, task_id, _import_project, replay_operations, overlay)
            return jsonify({"revision": revision, "operation": operation, "snapshot": updated})

    return blueprint
