"""Studio snapshot schema v2 constants and lightweight validation.

The schema intentionally uses JSON-compatible dictionaries and lists so callers do
not need a model dependency.  ``validate_snapshot`` returns all discovered errors;
``assert_valid_snapshot`` is convenient at API boundaries and in tests.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Sequence

SCHEMA_VERSION = 2
INITIAL_REVISION = 0
READ_ONLY_SOURCE = True

TOP_LEVEL_FIELDS = (
    "schemaVersion",
    "revision",
    "readOnlySource",
    "project",
    "scenes",
    "shots",
    "takes",
    "canvas",
    "compositions",
    "editOperations",
    "agentRuns",
    "jobs",
    "activity",
)

PROJECT_FIELDS = (
    "id",
    "taskId",
    "name",
    "workflowType",
    "description",
    "status",
    "thumbnailUrl",
    "createdAt",
    "modifiedAt",
)
SCENE_FIELDS = ("id", "name", "index", "shotIds")
SHOT_FIELDS = (
    "id",
    "sceneId",
    "index",
    "title",
    "summary",
    "narration",
    "duration",
    "transition",
    "cameraMovement",
    "shotType",
    "activeTakeIds",
    "sourceRefs",
    "availability",
)
TAKE_FIELDS = (
    "id",
    "shotId",
    "role",
    "kind",
    "version",
    "url",
    "available",
    "current",
    "metadataUrl",
    "sourcePath",
)
TRACK_FIELDS = ("id", "kind", "name", "locked", "muted", "clips")
CLIP_FIELDS = (
    "id",
    "shotId",
    "takeId",
    "start",
    "duration",
    "sourceIn",
    "sourceOut",
)
COMPOSITION_FIELDS = ("id", "duration", "finalVideoUrl", "tracks")
CANVAS_NODE_FIELDS = ("id", "shotId", "x", "y", "width", "height")
CANVAS_VIEWPORT_FIELDS = ("x", "y", "zoom")

COLLECTION_FIELDS = (
    "scenes",
    "shots",
    "takes",
    "compositions",
    "editOperations",
    "agentRuns",
    "jobs",
    "activity",
)


class SnapshotValidationError(ValueError):
    """Raised when a Studio snapshot does not conform to schema v2."""

    def __init__(self, errors: Sequence[str]):
        self.errors = list(errors)
        super().__init__("Invalid Studio snapshot: " + "; ".join(self.errors))


def empty_snapshot(project: Mapping[str, Any]) -> Dict[str, Any]:
    """Return a new, mutable schema-v2 snapshot around ``project`` metadata."""

    return {
        "schemaVersion": SCHEMA_VERSION,
        "revision": INITIAL_REVISION,
        "readOnlySource": READ_ONLY_SOURCE,
        "project": dict(project),
        "scenes": [],
        "shots": [],
        "takes": [],
        "canvas": {
            "nodes": [],
            "viewport": {"x": 0.0, "y": 0.0, "zoom": 1.0},
        },
        "compositions": [],
        "editOperations": [],
        "agentRuns": [],
        "jobs": [],
        "activity": [],
    }


def _missing(value: Mapping[str, Any], fields: Sequence[str], path: str) -> List[str]:
    return [f"{path}.{field} is required" for field in fields if field not in value]


def _finite_nonnegative(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) >= 0
    )


def validate_snapshot(snapshot: Any) -> List[str]:
    """Return schema violations without mutating ``snapshot``.

    This is deliberately a structural validator rather than a persistence model.
    It validates the contract consumed by Studio, identifier uniqueness and basic
    referential integrity while allowing additive metadata fields.
    """

    errors: List[str] = []
    if not isinstance(snapshot, Mapping):
        return ["snapshot must be an object"]

    errors.extend(_missing(snapshot, TOP_LEVEL_FIELDS, "snapshot"))
    if snapshot.get("schemaVersion") != SCHEMA_VERSION:
        errors.append(f"snapshot.schemaVersion must equal {SCHEMA_VERSION}")
    if snapshot.get("revision") != INITIAL_REVISION:
        errors.append(f"snapshot.revision must equal {INITIAL_REVISION}")
    if snapshot.get("readOnlySource") is not True:
        errors.append("snapshot.readOnlySource must be true")

    project = snapshot.get("project")
    if not isinstance(project, Mapping):
        errors.append("snapshot.project must be an object")
    else:
        errors.extend(_missing(project, PROJECT_FIELDS, "snapshot.project"))

    for field in COLLECTION_FIELDS:
        if not isinstance(snapshot.get(field), list):
            errors.append(f"snapshot.{field} must be an array")

    scenes = snapshot.get("scenes") if isinstance(snapshot.get("scenes"), list) else []
    shots = snapshot.get("shots") if isinstance(snapshot.get("shots"), list) else []
    takes = snapshot.get("takes") if isinstance(snapshot.get("takes"), list) else []
    compositions = (
        snapshot.get("compositions")
        if isinstance(snapshot.get("compositions"), list)
        else []
    )

    def validate_objects(items: Sequence[Any], fields: Sequence[str], path: str) -> None:
        seen = set()
        for index, item in enumerate(items):
            item_path = f"{path}[{index}]"
            if not isinstance(item, Mapping):
                errors.append(f"{item_path} must be an object")
                continue
            errors.extend(_missing(item, fields, item_path))
            item_id = item.get("id")
            if not isinstance(item_id, str) or not item_id:
                errors.append(f"{item_path}.id must be a non-empty string")
            elif item_id in seen:
                errors.append(f"{path} contains duplicate id {item_id!r}")
            seen.add(item_id)

    validate_objects(scenes, SCENE_FIELDS, "snapshot.scenes")
    validate_objects(shots, SHOT_FIELDS, "snapshot.shots")
    validate_objects(takes, TAKE_FIELDS, "snapshot.takes")
    validate_objects(compositions, COMPOSITION_FIELDS, "snapshot.compositions")

    scene_ids = {item.get("id") for item in scenes if isinstance(item, Mapping)}
    shot_ids = {item.get("id") for item in shots if isinstance(item, Mapping)}
    take_ids = {item.get("id") for item in takes if isinstance(item, Mapping)}

    for index, shot in enumerate(shots):
        if not isinstance(shot, Mapping):
            continue
        if shot.get("sceneId") not in scene_ids:
            errors.append(f"snapshot.shots[{index}].sceneId does not reference a scene")
        if not _finite_nonnegative(shot.get("duration")):
            errors.append(f"snapshot.shots[{index}].duration must be finite and nonnegative")
        active = shot.get("activeTakeIds")
        if not isinstance(active, Mapping):
            errors.append(f"snapshot.shots[{index}].activeTakeIds must be an object")
        else:
            for take_id in active.values():
                if take_id not in take_ids:
                    errors.append(
                        f"snapshot.shots[{index}].activeTakeIds references unknown take {take_id!r}"
                    )

    for index, take in enumerate(takes):
        if isinstance(take, Mapping) and take.get("shotId") not in shot_ids:
            errors.append(f"snapshot.takes[{index}].shotId does not reference a shot")

    canvas = snapshot.get("canvas")
    if not isinstance(canvas, Mapping):
        errors.append("snapshot.canvas must be an object")
    else:
        nodes = canvas.get("nodes")
        viewport = canvas.get("viewport")
        if not isinstance(nodes, list):
            errors.append("snapshot.canvas.nodes must be an array")
        else:
            validate_objects(nodes, CANVAS_NODE_FIELDS, "snapshot.canvas.nodes")
            for index, node in enumerate(nodes):
                if isinstance(node, Mapping) and node.get("shotId") not in shot_ids:
                    errors.append(
                        f"snapshot.canvas.nodes[{index}].shotId does not reference a shot"
                    )
        if not isinstance(viewport, Mapping):
            errors.append("snapshot.canvas.viewport must be an object")
        else:
            errors.extend(_missing(viewport, CANVAS_VIEWPORT_FIELDS, "snapshot.canvas.viewport"))

    for comp_index, composition in enumerate(compositions):
        if not isinstance(composition, Mapping):
            continue
        if not _finite_nonnegative(composition.get("duration")):
            errors.append(
                f"snapshot.compositions[{comp_index}].duration must be finite and nonnegative"
            )
        tracks = composition.get("tracks")
        if not isinstance(tracks, list):
            errors.append(f"snapshot.compositions[{comp_index}].tracks must be an array")
            continue
        validate_objects(
            tracks, TRACK_FIELDS, f"snapshot.compositions[{comp_index}].tracks"
        )
        for track_index, track in enumerate(tracks):
            if not isinstance(track, Mapping):
                continue
            clips = track.get("clips")
            clip_path = f"snapshot.compositions[{comp_index}].tracks[{track_index}].clips"
            if not isinstance(clips, list):
                errors.append(f"{clip_path} must be an array")
                continue
            validate_objects(clips, CLIP_FIELDS, clip_path)
            for clip_index, clip in enumerate(clips):
                if not isinstance(clip, Mapping):
                    continue
                if clip.get("shotId") not in shot_ids:
                    errors.append(f"{clip_path}[{clip_index}].shotId is unknown")
                take_id = clip.get("takeId")
                if take_id is not None and take_id not in take_ids:
                    errors.append(f"{clip_path}[{clip_index}].takeId is unknown")
                for field in ("start", "duration", "sourceIn", "sourceOut"):
                    if not _finite_nonnegative(clip.get(field)):
                        errors.append(
                            f"{clip_path}[{clip_index}].{field} must be finite and nonnegative"
                        )

    return errors


def assert_valid_snapshot(snapshot: Any) -> None:
    """Raise :class:`SnapshotValidationError` if ``snapshot`` is invalid."""

    errors = validate_snapshot(snapshot)
    if errors:
        raise SnapshotValidationError(errors)


__all__ = [
    "SCHEMA_VERSION",
    "INITIAL_REVISION",
    "READ_ONLY_SOURCE",
    "TOP_LEVEL_FIELDS",
    "SnapshotValidationError",
    "empty_snapshot",
    "validate_snapshot",
    "assert_valid_snapshot",
]
