"""Validation and deterministic replay of Studio edit commands."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any, Iterable

from .store import StudioError


SUPPORTED_COMMANDS = {
    "canvas.node.move",
    "canvas.layout.reset",
    "shot.update",
    "take.select",
    "clip.move",
    "clip.trim",
    "agent_run.create",
    "agent_run.reject",
    "agent_run.apply",
}
SHOT_FIELDS = {"title", "summary", "narration", "duration", "transition", "cameraMovement", "shotType"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _required_string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StudioError(f"{name} must be a non-empty string")
    return value


def _number(value: Any, name: str, *, minimum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StudioError(f"{name} must be a number")
    result = float(value)
    if minimum is not None and result < minimum:
        raise StudioError(f"{name} must be at least {minimum:g}")
    return result


def _find(items: Iterable[dict[str, Any]], item_id: str, kind: str) -> dict[str, Any]:
    match = next((item for item in items if item.get("id") == item_id), None)
    if match is None:
        raise StudioError(f"{kind} not found", 404, f"{kind}_not_found")
    return match


def _all_clips(snapshot: dict[str, Any]):
    for composition in snapshot.get("compositions", []):
        for track in composition.get("tracks", []):
            for clip in track.get("clips", []):
                yield composition, track, clip


def _find_clip(snapshot: dict[str, Any], clip_id: str):
    matches = [(composition, track, clip) for composition, track, clip in _all_clips(snapshot) if clip.get("id") == clip_id]
    if not matches:
        raise StudioError("clip not found", 404, "clip_not_found")
    if len(matches) > 1:
        raise StudioError("clip id is ambiguous", 400, "ambiguous_clip")
    return matches[0]


def normalize_command(snapshot: dict[str, Any], command: Any) -> dict[str, Any]:
    """Validate a command and capture any baseline data needed for replay."""
    if not isinstance(command, dict):
        raise StudioError("command must be an object")
    command_type = command.get("type")
    if command_type not in SUPPORTED_COMMANDS:
        raise StudioError("Unsupported command type", 400, "unsupported_command")
    payload = command.get("payload", {})
    if not isinstance(payload, dict):
        raise StudioError("command.payload must be an object")
    payload = copy.deepcopy(payload)

    if command_type == "canvas.node.move":
        node = _find(snapshot.get("canvas", {}).get("nodes", []), _required_string(payload.get("nodeId"), "nodeId"), "node")
        payload = {"nodeId": node["id"], "x": _number(payload.get("x"), "x"), "y": _number(payload.get("y"), "y")}
    elif command_type == "canvas.layout.reset":
        # A reset is stable on reload even if the importer later changes.
        payload = {"nodes": copy.deepcopy(snapshot.get("canvas", {}).get("nodes", [])), "viewport": {"x": 0, "y": 0, "zoom": 1}}
    elif command_type == "shot.update":
        shot_id = _required_string(payload.get("shotId"), "shotId")
        _find(snapshot.get("shots", []), shot_id, "shot")
        changes = payload.get("changes", payload.get("patch"))
        if changes is None:
            changes = {key: value for key, value in payload.items() if key != "shotId"}
        if not isinstance(changes, dict) or not changes:
            raise StudioError("changes or patch must be a non-empty object")
        # The Stage inspector groups notes under ``patch.metadata`` while the
        # normalized v2 shot keeps those editable values at the top level.
        if set(changes) == {"metadata"} and isinstance(changes["metadata"], dict):
            metadata = changes["metadata"]
            changes = {
                key: value
                for key, value in {
                    "title": metadata.get("title"),
                    "narration": metadata.get("narration"),
                    "summary": metadata.get("summary", metadata.get("notes")),
                }.items()
                if value is not None
            }
        changes = copy.deepcopy(changes)
        if "description" in changes and "summary" not in changes:
            changes["summary"] = changes.pop("description")
        unknown = set(changes) - SHOT_FIELDS
        if unknown:
            raise StudioError("Shot field is not editable", 400, "invalid_shot_field", fields=sorted(unknown))
        if "duration" in changes:
            changes["duration"] = _number(changes["duration"], "duration", minimum=0)
        payload = {"shotId": shot_id, "changes": changes}
    elif command_type == "take.select":
        take_id = _required_string(payload.get("takeId"), "takeId")
        take = _find(snapshot.get("takes", []), take_id, "take")
        shot_id = payload.get("shotId", take.get("shotId"))
        _find(snapshot.get("shots", []), _required_string(shot_id, "shotId"), "shot")
        if take.get("shotId") != shot_id:
            raise StudioError("take does not belong to shot", 400, "invalid_take")
        role = _required_string(take.get("role"), "take.role")
        payload = {"shotId": shot_id, "takeId": take_id, "role": role}
    elif command_type in {"clip.move", "clip.trim"}:
        clip_id = _required_string(payload.get("clipId"), "clipId")
        _, track, clip = _find_clip(snapshot, clip_id)
        if command_type == "clip.move":
            result: dict[str, Any] = {"clipId": clip_id, "start": _number(payload.get("start"), "start", minimum=0)}
            target_track_id = payload.get("trackId", payload.get("targetTrackId"))
            if target_track_id is not None:
                _required_string(target_track_id, "trackId")
                tracks = [t for c in snapshot.get("compositions", []) for t in c.get("tracks", [])]
                _find(tracks, target_track_id, "track")
                result["trackId"] = target_track_id
            payload = result
        else:
            changes = {"clipId": clip_id}
            for key in ("start", "duration", "sourceIn", "sourceOut"):
                if key in payload:
                    changes[key] = _number(payload[key], key, minimum=0)
            if len(changes) == 1:
                raise StudioError("clip.trim requires at least one trim field")
            duration = changes.get("duration", clip.get("duration", 0))
            source_in = changes.get("sourceIn", clip.get("sourceIn", 0))
            source_out = changes.get("sourceOut", clip.get("sourceOut", source_in + duration))
            if source_out < source_in:
                raise StudioError("sourceOut must not precede sourceIn")
            payload = changes
    elif command_type == "agent_run.create":
        run = payload.get("run")
        if not isinstance(run, dict):
            raise StudioError("run must be an object")
        run = copy.deepcopy(run)
        run_id = _required_string(run.get("id"), "run.id")
        _required_string(run.get("prompt"), "run.prompt")
        if run.get("status") not in {"draft", "planned"}:
            raise StudioError("run.status must be draft or planned")
        proposed = run.get("proposedOperations", [])
        if not isinstance(proposed, list):
            raise StudioError("run.proposedOperations must be an array")
        if any(existing.get("id") == run_id for existing in snapshot.get("agentRuns", [])):
            raise StudioError("agent run already exists", 409, "agent_run_exists")
        now = utc_now()
        run.setdefault("createdAt", now)
        run.setdefault("updatedAt", run["createdAt"])
        payload = {"run": run}
    elif command_type in {"agent_run.reject", "agent_run.apply"}:
        run_id = _required_string(payload.get("agentRunId"), "agentRunId")
        run = _find(snapshot.get("agentRuns", []), run_id, "agent_run")
        if run.get("status") in {"applied", "rejected"}:
            raise StudioError("agent run is already resolved", 409, "agent_run_resolved")
        payload = {"agentRunId": run_id}
        if command_type == "agent_run.apply":
            requested_ids = payload_ids = command.get("payload", {}).get("operationIds")
            if requested_ids is not None and (not isinstance(requested_ids, list) or not all(isinstance(value, str) for value in requested_ids)):
                raise StudioError("operationIds must be an array of strings")
            proposed = run.get("proposedOperations", [])
            selected = [item for item in proposed if requested_ids is None or item.get("id") in requested_ids]
            if requested_ids is not None and len(selected) != len(set(requested_ids)):
                raise StudioError("Unknown proposed operation id", 404, "operation_not_found")
            normalized = []
            working = copy.deepcopy(snapshot)
            for item in selected:
                nested = normalize_command(working, item)
                if nested["type"].startswith("agent_run."):
                    raise StudioError("Agent runs cannot propose agent-run commands")
                apply_command(working, nested)
                normalized.append({"id": item.get("id"), **nested})
            payload["operations"] = normalized
            payload["operationIds"] = [item.get("id") for item in normalized]

    return {"type": command_type, "payload": payload}


def apply_command(snapshot: dict[str, Any], command: dict[str, Any]) -> None:
    command_type, payload = command["type"], command["payload"]
    if command_type == "canvas.node.move":
        _find(snapshot["canvas"]["nodes"], payload["nodeId"], "node").update(x=payload["x"], y=payload["y"])
    elif command_type == "canvas.layout.reset":
        snapshot.setdefault("canvas", {})["nodes"] = copy.deepcopy(payload["nodes"])
        snapshot["canvas"]["viewport"] = copy.deepcopy(payload["viewport"])
    elif command_type == "shot.update":
        _find(snapshot["shots"], payload["shotId"], "shot").update(copy.deepcopy(payload["changes"]))
    elif command_type == "take.select":
        shot_id, take_id = payload["shotId"], payload["takeId"]
        selected_take = _find(snapshot.get("takes", []), take_id, "take")
        role = payload.get("role") or selected_take.get("role")
        shot = _find(snapshot["shots"], shot_id, "shot")
        # Schema v2 tracks one active take per media role.  Tolerate an old
        # list-shaped overlay by rebuilding the role map from the current
        # normalized takes before updating the selected role.
        active = shot.get("activeTakeIds")
        if not isinstance(active, dict):
            active = {
                take.get("role"): take.get("id")
                for take in snapshot.get("takes", [])
                if take.get("shotId") == shot_id and take.get("current") and take.get("role")
            }
        else:
            active = copy.deepcopy(active)
        active[role] = take_id
        shot["activeTakeIds"] = active
        for take in snapshot.get("takes", []):
            if take.get("shotId") == shot_id and take.get("role") == role:
                take["current"] = take.get("id") == take_id
    elif command_type == "clip.move":
        _, old_track, clip = _find_clip(snapshot, payload["clipId"])
        clip["start"] = payload["start"]
        if payload.get("trackId") and old_track.get("id") != payload["trackId"]:
            tracks = [t for c in snapshot.get("compositions", []) for t in c.get("tracks", [])]
            target = _find(tracks, payload["trackId"], "track")
            old_track["clips"].remove(clip)
            target.setdefault("clips", []).append(clip)
    elif command_type == "clip.trim":
        _, _, clip = _find_clip(snapshot, payload["clipId"])
        clip.update({key: value for key, value in payload.items() if key != "clipId"})
    elif command_type == "agent_run.create":
        snapshot.setdefault("agentRuns", []).append(copy.deepcopy(payload["run"]))
    elif command_type == "agent_run.reject":
        run = _find(snapshot.setdefault("agentRuns", []), payload["agentRunId"], "agent_run")
        run.update(status="rejected", updatedAt=command.get("createdAt", utc_now()))
    elif command_type == "agent_run.apply":
        for nested in payload.get("operations", []):
            apply_command(snapshot, nested)
        run = _find(snapshot.setdefault("agentRuns", []), payload["agentRunId"], "agent_run")
        run.update(status="applied", appliedOperationIds=payload.get("operationIds", []), updatedAt=command.get("createdAt", utc_now()))


def replay_operations(snapshot: dict[str, Any], operations: list[dict[str, Any]]) -> dict[str, Any]:
    snapshot.setdefault("editOperations", [])
    snapshot.setdefault("agentRuns", [])
    snapshot.setdefault("activity", [])
    for operation in operations:
        apply_command(snapshot, operation)
        snapshot["editOperations"].append(copy.deepcopy(operation))
        snapshot["activity"].append({
            "id": operation["id"],
            "type": operation["type"],
            "revision": operation["revision"],
            "createdAt": operation["createdAt"],
            "requestId": operation["requestId"],
        })
    return snapshot
