"""Read-only importer from legacy Artalor task folders to Studio schema v2.

Public entrypoint::

    snapshot = import_project(task_root, task_id)

``task_root`` may be the repository root, a ``task_data``/``showcase`` root, or
an already-resolved task directory.  The importer only performs filesystem reads;
it never instantiates legacy workflow/version managers and never writes source
files.  Missing and malformed legacy data is represented by deterministic
placeholders rather than repaired on disk.
"""

from __future__ import annotations

import datetime as _datetime
import json
import math
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote

try:  # Supports both ``backend.studio`` and a direct ``studio`` package import.
    from .schema import assert_valid_snapshot, empty_snapshot
except ImportError:  # pragma: no cover - useful for direct script/module loading
    from schema import assert_valid_snapshot, empty_snapshot

MEDIA_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".mp4",
    ".mov",
    ".webm",
    ".mp3",
    ".wav",
    ".m4a",
    ".aac",
}
ROLE_KIND = {
    "image_first": "image",
    "image_last": "image",
    "video": "video",
    "voiceover": "audio",
}
ROLE_EXTENSION = {
    "image_first": ".png",
    "image_last": ".png",
    "video": ".mp4",
    "voiceover": ".mp3",
}
SHOT_ROLES = tuple(ROLE_KIND)
_WORKFLOW_TYPES = ("narrative", "story", "ad")
_VERSION_RE = re.compile(r"(?:^|[_-])v(\d+)(?:\D|$)", re.IGNORECASE)
_SUB_VIDEO_RE = re.compile(r"^sub_video_(\d+)$")
_TASK_TIME_RE = re.compile(r"(\d{14})$")
_DURATION_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


def resolve_task_path(task_root: os.PathLike[str] | str, task_id: str) -> Path:
    """Safely resolve ``task_id`` below an accepted legacy task root.

    Traversal, absolute IDs, NULs and symlink escapes are rejected.  Resolution
    order is direct task directory, ``task_data`` then ``showcase``.
    """

    if not isinstance(task_id, str) or not task_id or "\x00" in task_id:
        raise ValueError("task_id must be a non-empty safe path component")
    if task_id in {".", ".."} or Path(task_id).name != task_id or "/" in task_id or "\\" in task_id:
        raise ValueError("task_id must be a single safe path component")

    root = Path(task_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(str(root))

    candidates: List[Tuple[Path, Path]] = []
    if root.name == task_id:
        candidates.append((root, root.parent))
    candidates.extend(
        [
            (root / task_id, root),
            (root / "task_data" / task_id, root / "task_data"),
            (root / "showcase" / task_id, root / "showcase"),
        ]
    )
    seen = set()
    for candidate, boundary in candidates:
        key = str(candidate)
        if key in seen or not candidate.is_dir():
            continue
        seen.add(key)
        resolved = candidate.resolve(strict=True)
        boundary_resolved = boundary.resolve(strict=True)
        try:
            resolved.relative_to(boundary_resolved)
        except ValueError:
            continue
        return resolved
    raise FileNotFoundError(f"Task {task_id!r} not found below {root}")


def _load_json(path: Path) -> Mapping[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, Mapping) else {}
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return {}


def _version_number(path: Path) -> int:
    match = _VERSION_RE.search(path.stem)
    return int(match.group(1)) if match else 0


def _latest_json(task_path: Path, stem: str) -> Optional[Path]:
    candidates = [path for path in task_path.glob(f"{stem}*.json") if path.is_file()]
    if not candidates:
        return None
    return sorted(candidates, key=lambda path: (_version_number(path), path.name))[-1]


def detect_workflow_type(task_path: os.PathLike[str] | str, task_id: str = "") -> str:
    """Detect ``narrative``, ``story`` or ``ad`` from files, config and ID."""

    path = Path(task_path)
    names = {item.name.lower() for item in path.iterdir()} if path.is_dir() else set()
    if any(name.startswith("narrative_analysis") for name in names) or "narrative_input.txt" in names:
        return "narrative"
    if any(name.startswith("story_analysis") for name in names) or "story_input.txt" in names:
        return "story"
    if any(name.startswith(("product_analysis", "script_writing")) for name in names):
        return "ad"

    config = _load_json(path / "workflow_config.json")
    config_text = json.dumps(config, ensure_ascii=True, sort_keys=True).lower()
    combined = f"{task_id or path.name} {config_text}".lower()
    for workflow_type in _WORKFLOW_TYPES:
        if workflow_type in combined:
            return workflow_type
    # Storyboard-only legacy tasks are historically advertisements unless other
    # evidence identifies them as story/narrative.
    return "ad"


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _duration(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
    elif isinstance(value, str):
        match = _DURATION_RE.search(value.replace(",", "."))
        if not match:
            return None
        try:
            number = float(match.group(0))
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return round(number, 6)


def _ordered_segments(task_path: Path, workflow_type: str, data_version: Mapping[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[Path]]:
    source: Optional[Path]
    raw_segments: Any = None
    if workflow_type == "narrative":
        source = _latest_json(task_path, "narrative_analysis")
        document = _load_json(source) if source else {}
        raw_segments = document.get("segments")
    else:
        source = _latest_json(task_path, "storyboard_design")
        document = _load_json(source) if source else {}
        for key in ("storyboard_frames", "storyboard", "ad_storyboard", "frames", "segments"):
            candidate = document.get(key)
            if isinstance(candidate, list) and candidate:
                raw_segments = candidate
                break

    indexed: List[Tuple[int, int, Dict[str, Any]]] = []
    if isinstance(raw_segments, list):
        for position, value in enumerate(raw_segments):
            if not isinstance(value, Mapping):
                continue
            raw_index = value.get("segment_index", value.get("frame_id", position))
            try:
                sort_index = int(raw_index)
            except (TypeError, ValueError):
                sort_index = position
            indexed.append((sort_index, position, dict(value)))
        indexed.sort(key=lambda item: (item[0], item[1]))

    if not indexed:
        discovered = set()
        for key in data_version:
            match = _SUB_VIDEO_RE.match(str(key))
            if match:
                discovered.add(int(match.group(1)))
        try:
            for child in task_path.iterdir():
                match = _SUB_VIDEO_RE.match(child.name)
                if child.is_dir() and match:
                    discovered.add(int(match.group(1)))
        except OSError:
            pass
        indexed = [(index, index, {"segment_index": index}) for index in sorted(discovered)]

    return [item[2] for item in indexed], source


def _safe_relative(value: str, task_path: Path, task_id: str) -> Optional[str]:
    """Convert absolute, stale and mixed legacy paths to a task-relative path."""

    raw = value.strip().replace("\\", "/")
    if not raw:
        return None
    raw_without_url = raw.split("?", 1)[0].split("#", 1)[0]

    # Current-machine absolute path.
    try:
        absolute = Path(raw_without_url).expanduser()
        if absolute.is_absolute():
            normalized = absolute.resolve(strict=False)
            try:
                return normalized.relative_to(task_path).as_posix()
            except ValueError:
                pass
    except (OSError, RuntimeError, ValueError):
        pass

    parts = [part for part in raw_without_url.split("/") if part not in ("", ".")]
    suffix: Optional[List[str]] = None
    positions = [index for index, part in enumerate(parts) if part == task_id]
    if positions:
        suffix = parts[positions[-1] + 1 :]
    if suffix is None:
        for marker in ("task_data", "showcase"):
            if marker in parts:
                marker_index = len(parts) - 1 - parts[::-1].index(marker)
                following = parts[marker_index + 1 :]
                if following and following[0] == task_id:
                    following = following[1:]
                suffix = following
                break
    if suffix is None:
        for index, part in enumerate(parts):
            if _SUB_VIDEO_RE.match(part) or part in {
                "audios",
                "final_videos",
                "upload",
                "character_reference",
            }:
                suffix = parts[index:]
                break
    if suffix is None and not Path(raw_without_url).is_absolute():
        suffix = parts

    if not suffix:
        # Last-resort relocation for stale absolute paths from another machine.
        basename = Path(raw_without_url).name
        if basename:
            matches = sorted(
                (path for path in task_path.rglob(basename) if path.is_file()),
                key=lambda path: path.relative_to(task_path).as_posix(),
            )
            if matches:
                return matches[0].relative_to(task_path).as_posix()
        return None
    if any(part in ("..", "") for part in suffix):
        return None
    return PurePosixPath(*suffix).as_posix()


def _canonical_url(task_id: str, relative: str) -> str:
    components = [quote(task_id, safe="")] + [
        quote(part, safe="-._~") for part in PurePosixPath(relative).parts
    ]
    return "/projects/" + "/".join(components)


def _asset_location(raw: Any, task_path: Path, task_id: str) -> Tuple[Optional[str], Optional[str], bool]:
    if not isinstance(raw, str):
        return None, None, False
    relative = _safe_relative(raw, task_path, task_id)
    if not relative:
        return None, None, False
    try:
        local = (task_path / relative).resolve(strict=False)
        local.relative_to(task_path)
        available = local.is_file()
    except (OSError, RuntimeError, ValueError):
        available = False
    return relative, _canonical_url(task_id, relative), available


def _sidecar(relative: str, task_path: Path, task_id: str) -> Tuple[Optional[str], Mapping[str, Any]]:
    path = task_path / relative
    metadata = path.with_suffix(".json")
    if not metadata.is_file():
        return None, {}
    rel = metadata.relative_to(task_path).as_posix()
    return _canonical_url(task_id, rel), _load_json(metadata)


def _disk_role_assets(task_path: Path, shot_index: int, role: str) -> List[str]:
    directory = task_path / f"sub_video_{shot_index}"
    if not directory.is_dir():
        return []
    values = []
    try:
        for path in directory.iterdir():
            if (
                path.is_file()
                and path.suffix.lower() in MEDIA_EXTENSIONS
                and (path.stem == role or path.stem.startswith(role + "_"))
            ):
                values.append(path.relative_to(task_path).as_posix())
    except OSError:
        return []
    return sorted(values, key=lambda value: (_version_number(Path(value)), value))


def _entry_values(entry: Any) -> Tuple[List[str], Optional[str]]:
    if not isinstance(entry, Mapping):
        return [], None
    history = entry.get("historical_version", entry.get("historical_versions", []))
    values = [value for value in history if isinstance(value, str)] if isinstance(history, list) else []
    current = entry.get("curr_version", entry.get("current_version"))
    return values, current if isinstance(current, str) else None


def _build_takes(
    task_path: Path,
    task_id: str,
    shot_index: int,
    shot_id: str,
    data_version: Mapping[str, Any],
) -> Tuple[List[Dict[str, Any]], Dict[str, str], Dict[str, bool], Dict[str, float]]:
    group = data_version.get(f"sub_video_{shot_index}")
    group = group if isinstance(group, Mapping) else {}
    takes: List[Dict[str, Any]] = []
    active: Dict[str, str] = {}
    availability: Dict[str, bool] = {}
    metadata_durations: Dict[str, float] = {}

    for role in SHOT_ROLES:
        history, current_raw = _entry_values(group.get(role))
        candidates: List[str] = history + ([current_raw] if current_raw else [])
        candidates.extend(_disk_role_assets(task_path, shot_index, role))

        records: List[Tuple[str, str, bool]] = []
        seen = set()
        for raw in candidates:
            relative, url, available = _asset_location(raw, task_path, task_id)
            if relative is None or url is None or relative in seen:
                continue
            seen.add(relative)
            records.append((relative, url, available))

        current_relative = _asset_location(current_raw, task_path, task_id)[0] if current_raw else None
        if not records:
            relative = f"sub_video_{shot_index}/{role}_v0{ROLE_EXTENSION[role]}"
            records = [(relative, _canonical_url(task_id, relative), False)]
            versions = [0]
        else:
            versions = []
            used = set()
            next_version = 1
            for relative, _url, _available in records:
                suggested = _version_number(Path(relative)) or next_version
                while suggested in used:
                    suggested += 1
                used.add(suggested)
                versions.append(suggested)
                next_version = max(next_version, suggested + 1)

        current_record_index: Optional[int] = None
        if current_relative:
            for index, record in enumerate(records):
                if record[0] == current_relative:
                    current_record_index = index
        if current_record_index is None:
            available_indices = [index for index, record in enumerate(records) if record[2]]
            current_record_index = available_indices[-1] if available_indices else len(records) - 1

        for index, (relative, url, available) in enumerate(records):
            version = versions[index]
            take_id = f"take:{shot_id}:{role}:{version}"
            metadata_url, metadata = _sidecar(relative, task_path, task_id)
            media_duration = _duration(metadata.get("duration"))
            if media_duration is not None:
                metadata_durations[role] = media_duration
            take = {
                "id": take_id,
                "shotId": shot_id,
                "role": role,
                "kind": ROLE_KIND[role],
                "version": version,
                "url": url,
                "available": available,
                "current": index == current_record_index,
                "metadataUrl": metadata_url,
                "sourcePath": relative,
                "placeholder": not available,
            }
            takes.append(take)
            if index == current_record_index:
                active[role] = take_id
                availability[role] = available

    return takes, active, availability, metadata_durations


def _global_asset(
    task_path: Path,
    task_id: str,
    data_version: Mapping[str, Any],
    key: str,
    default_relative: str,
) -> Dict[str, Any]:
    history, current_raw = _entry_values(data_version.get(key))
    paths = history + ([current_raw] if current_raw else [])
    disk_patterns = {
        "final_video": ("final_videos", "final*"),
        "bgm": ("audios", "bgm*"),
        "voiceover": ("audios", "voiceover*"),
    }
    directory_name, pattern = disk_patterns.get(key, ("", ""))
    directory = task_path / directory_name
    if directory.is_dir():
        disk_assets = sorted(
            (
                path
                for path in directory.glob(pattern)
                if path.is_file() and path.suffix.lower() in MEDIA_EXTENSIONS
            ),
            key=lambda path: (_version_number(path), path.name),
        )
        paths.extend(path.relative_to(task_path).as_posix() for path in disk_assets)
    records = []
    seen = set()
    for raw in paths:
        relative, url, available = _asset_location(raw, task_path, task_id)
        if relative and url and relative not in seen:
            seen.add(relative)
            records.append({"url": url, "sourcePath": relative, "available": available})
    if not records:
        relative = default_relative
        records.append(
            {
                "url": _canonical_url(task_id, relative),
                "sourcePath": relative,
                "available": (task_path / relative).is_file(),
            }
        )
    current_relative = _asset_location(current_raw, task_path, task_id)[0] if current_raw else None
    selected = next(
        (record for record in reversed(records) if record["sourcePath"] == current_relative),
        next((record for record in reversed(records) if record["available"]), records[-1]),
    )
    return {
        "url": selected["url"],
        "available": selected["available"],
        "sourcePath": selected["sourcePath"],
        "history": records,
    }


def _slot_durations(task_path: Path, global_voiceover: Mapping[str, Any]) -> List[float]:
    relative = global_voiceover.get("sourcePath")
    if not isinstance(relative, str):
        return []
    metadata = _load_json((task_path / relative).with_suffix(".json"))
    values = metadata.get("segment_slot_durations")
    if not isinstance(values, list):
        values = metadata.get("segment_durations")
    result = []
    if isinstance(values, list):
        for value in values:
            parsed = _duration(value)
            result.append(parsed if parsed is not None else 0.0)
    return result


def _final_duration(task_path: Path, final_asset: Mapping[str, Any]) -> Optional[float]:
    relative = final_asset.get("sourcePath")
    if not isinstance(relative, str):
        return None
    metadata = _load_json((task_path / relative).with_suffix(".json"))
    direct = _duration(metadata.get("duration"))
    if direct is not None:
        return direct
    critic = metadata.get("critic")
    if isinstance(critic, Mapping):
        scores = critic.get("scores")
        if isinstance(scores, Mapping):
            return _duration(scores.get("duration"))
    return None


def _iso_from_timestamp(timestamp: float) -> str:
    return _datetime.datetime.fromtimestamp(timestamp, tz=_datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _project_times(task_path: Path, task_id: str) -> Tuple[str, str]:
    match = _TASK_TIME_RE.search(task_id)
    created: Optional[_datetime.datetime] = None
    if match:
        try:
            created = _datetime.datetime.strptime(match.group(1), "%Y%m%d%H%M%S").replace(
                tzinfo=_datetime.timezone.utc
            )
        except ValueError:
            created = None
    try:
        stat = task_path.stat()
        created_at = created.isoformat().replace("+00:00", "Z") if created else _iso_from_timestamp(stat.st_ctime)
        modified_at = _iso_from_timestamp(stat.st_mtime)
    except OSError:
        created_at = created.isoformat().replace("+00:00", "Z") if created else ""
        modified_at = created_at
    return created_at, modified_at


def _project_status(task_path: Path, shots: Sequence[Mapping[str, Any]]) -> str:
    if (task_path / "__complete__").exists():
        return "complete"
    if (task_path / "__stop_requested__").exists():
        return "stopped"
    if any(any(bool(value) for value in shot.get("availability", {}).values()) for shot in shots):
        return "partial"
    return "draft"


def _source_ref(path: Optional[Path], task_path: Path, task_id: str) -> Optional[str]:
    if path is None:
        return None
    try:
        return _canonical_url(task_id, path.relative_to(task_path).as_posix())
    except ValueError:
        return None


def _pick_active_take(
    shot: Mapping[str, Any], takes_by_id: Mapping[str, Mapping[str, Any]], roles: Sequence[str]
) -> Optional[str]:
    active = shot.get("activeTakeIds", {})
    if not isinstance(active, Mapping):
        return None
    fallback = None
    for role in roles:
        take_id = active.get(role)
        if not isinstance(take_id, str):
            continue
        fallback = fallback or take_id
        take = takes_by_id.get(take_id, {})
        if take.get("available"):
            return take_id
    return fallback


def _clip(track_id: str, shot: Mapping[str, Any], take_id: Optional[str], start: float) -> Dict[str, Any]:
    duration = float(shot["duration"])
    return {
        "id": f"clip:{track_id}:{shot['id']}",
        "shotId": shot["id"],
        "takeId": take_id,
        "start": round(start, 6),
        "duration": duration,
        "sourceIn": 0.0,
        "sourceOut": duration,
    }


def _build_composition(
    shots: Sequence[Mapping[str, Any]],
    takes: Sequence[Mapping[str, Any]],
    final_asset: Mapping[str, Any],
    bgm_asset: Mapping[str, Any],
    final_duration: Optional[float],
) -> Dict[str, Any]:
    composition_id = "main"
    takes_by_id = {take["id"]: take for take in takes}
    offsets: List[float] = []
    cursor = 0.0
    for shot in shots:
        offsets.append(cursor)
        cursor = round(cursor + float(shot["duration"]), 6)
    composition_duration = final_duration if final_duration is not None else cursor

    track_specs = (
        ("visual", "Visual"),
        ("dialogue", "Dialogue"),
        ("music", "Music"),
        ("caption", "Captions"),
    )
    tracks = []
    for kind, name in track_specs:
        track_id = f"track:{composition_id}:{kind}"
        clips = []
        if kind == "visual":
            for shot, start in zip(shots, offsets):
                take_id = _pick_active_take(shot, takes_by_id, ("video", "image_first", "image_last"))
                clips.append(_clip(track_id, shot, take_id, start))
        elif kind == "dialogue":
            for shot, start in zip(shots, offsets):
                take_id = _pick_active_take(shot, takes_by_id, ("voiceover",))
                clips.append(_clip(track_id, shot, take_id, start))
        elif kind == "caption":
            for shot, start in zip(shots, offsets):
                clip = _clip(track_id, shot, None, start)
                clip["text"] = shot.get("narration", "")
                clips.append(clip)
        elif shots:
            clip = _clip(track_id, shots[0], None, 0.0)
            clip["duration"] = float(composition_duration)
            clip["sourceOut"] = float(composition_duration)
            clip["url"] = bgm_asset.get("url")
            clip["available"] = bool(bgm_asset.get("available"))
            clips.append(clip)
        tracks.append(
            {
                "id": track_id,
                "kind": kind,
                "name": name,
                "locked": False,
                "muted": False,
                "clips": clips,
            }
        )

    return {
        "id": composition_id,
        "duration": float(composition_duration),
        "finalVideoUrl": final_asset.get("url"),
        "tracks": tracks,
    }


def import_project(task_root: os.PathLike[str] | str, task_id: str) -> Dict[str, Any]:
    """Import one legacy task as a deterministic, read-only Studio v2 snapshot.

    The returned value is newly allocated on every call.  Existing source JSON,
    metadata and assets are never changed, even for incomplete or malformed tasks.
    """

    task_path = resolve_task_path(task_root, task_id)
    workflow_type = detect_workflow_type(task_path, task_id)
    data_version = _load_json(task_path / "data_version.json")
    segments, segment_source = _ordered_segments(task_path, workflow_type, data_version)

    final_asset = _global_asset(
        task_path,
        task_id,
        data_version,
        "final_video",
        "final_videos/final_complete_video_v0.mp4",
    )
    bgm_asset = _global_asset(task_path, task_id, data_version, "bgm", "audios/bgm_v0.mp3")
    global_voiceover = _global_asset(
        task_path, task_id, data_version, "voiceover", "audios/voiceover_v0.mp3"
    )
    slot_durations = _slot_durations(task_path, global_voiceover)

    scene_id = "scene:main"
    shots: List[Dict[str, Any]] = []
    takes: List[Dict[str, Any]] = []
    source_url = _source_ref(segment_source, task_path, task_id)
    for index, segment in enumerate(segments):
        shot_id = f"shot:{index}"
        shot_takes, active, availability, media_durations = _build_takes(
            task_path, task_id, index, shot_id, data_version
        )
        takes.extend(shot_takes)

        duration = slot_durations[index] if index < len(slot_durations) and slot_durations[index] > 0 else None
        if duration is None:
            duration = media_durations.get("voiceover") or media_durations.get("video")
        if duration is None:
            duration = _duration(segment.get("duration"))
        if duration is None:
            duration = 0.0

        title = _as_text(
            segment.get("heading")
            or segment.get("scene_summary")
            or segment.get("scene_type")
            or f"Shot {index + 1}"
        )
        narration = _as_text(
            segment.get("narration")
            or segment.get("segment_text")
            or segment.get("voiceover")
            or segment.get("text_overlay")
        )
        summary = _as_text(
            segment.get("scene_summary")
            or segment.get("video_description")
            or segment.get("image_prompt")
            or segment.get("first_image_description")
        )
        refs = [source_url] if source_url else []
        shots.append(
            {
                "id": shot_id,
                "sceneId": scene_id,
                "index": index,
                "title": title,
                "summary": summary,
                "narration": narration,
                "duration": float(duration),
                "transition": _as_text(segment.get("transition")),
                "cameraMovement": _as_text(segment.get("camera_movement")),
                "shotType": _as_text(
                    segment.get("shot_type") or segment.get("visual_type") or segment.get("scene_type")
                ),
                "activeTakeIds": active,
                "sourceRefs": refs,
                "availability": availability,
            }
        )

    scene = {
        "id": scene_id,
        "name": "Main",
        "index": 0,
        "shotIds": [shot["id"] for shot in shots],
    }
    canvas_nodes = []
    for index, shot in enumerate(shots):
        column = index % 4
        row = index // 4
        canvas_nodes.append(
            {
                "id": f"canvas-node:{shot['id']}",
                "shotId": shot["id"],
                "x": float(column * 360),
                "y": float(row * 240),
                "width": 320.0,
                "height": 180.0,
            }
        )

    created_at, modified_at = _project_times(task_path, task_id)
    description = ""
    if segments:
        description = _as_text(
            segments[0].get("scene_summary")
            or segments[0].get("heading")
            or segments[0].get("narration")
        )
    thumbnail_relative = "thumbnail_composite.jpg"
    thumbnail_url = (
        _canonical_url(task_id, thumbnail_relative)
        if (task_path / thumbnail_relative).is_file()
        else None
    )
    project = {
        "id": f"project:{task_id}",
        "taskId": task_id,
        "name": task_id,
        "workflowType": workflow_type,
        "description": description,
        "status": _project_status(task_path, shots),
        "thumbnailUrl": thumbnail_url,
        "createdAt": created_at,
        "modifiedAt": modified_at,
        "assets": {
            "finalVideo": final_asset,
            "bgm": bgm_asset,
            "voiceover": global_voiceover,
        },
    }
    snapshot = empty_snapshot(project)
    snapshot["scenes"] = [scene]
    snapshot["shots"] = shots
    snapshot["takes"] = takes
    snapshot["canvas"] = {
        "nodes": canvas_nodes,
        "viewport": {"x": 0.0, "y": 0.0, "zoom": 1.0},
    }
    snapshot["compositions"] = [
        _build_composition(
            shots,
            takes,
            final_asset,
            bgm_asset,
            _final_duration(task_path, final_asset),
        )
    ]
    assert_valid_snapshot(snapshot)
    return snapshot


__all__ = ["detect_workflow_type", "resolve_task_path", "import_project"]
