"""Deterministic, offline tests for the legacy-to-Studio v2 importer."""
from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).with_name("studio_fixtures")
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from studio.importer import import_project, resolve_task_path
from studio.schema import assert_valid_snapshot


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


@pytest.mark.parametrize(
    ("task_id", "workflow", "shot_count"),
    [
        ("ad_complete", "ad", 2),
        ("story_missing_storyboard", "story", 1),
        ("narrative_null_versions", "narrative", 2),
    ],
)
def test_imports_synthetic_workflow_shapes_without_writes(task_id, workflow, shot_count):
    before = _tree_digest(FIXTURES / task_id)
    first = import_project(FIXTURES, task_id)
    second = import_project(FIXTURES, task_id)

    assert first == second
    assert _tree_digest(FIXTURES / task_id) == before
    assert_valid_snapshot(first)
    assert first["schemaVersion"] == 2
    assert first["revision"] == 0
    assert first["readOnlySource"] is True
    assert first["project"]["workflowType"] == workflow
    assert len(first["shots"]) == shot_count
    assert len({item["id"] for item in first["shots"]}) == shot_count


def test_absolute_paths_versions_and_missing_assets_are_normalized():
    snapshot = import_project(FIXTURES, "ad_complete")
    shot = snapshot["shots"][0]
    takes = [take for take in snapshot["takes"] if take["shotId"] == shot["id"]]

    selected_video = next(take for take in takes if take["id"] == shot["activeTakeIds"]["video"])
    assert selected_video["version"] == 2
    assert selected_video["sourcePath"] == "sub_video_0/video_v2.mp4"
    assert selected_video["url"] == "/projects/ad_complete/sub_video_0/video_v2.mp4"
    assert selected_video["available"] is True
    assert all(not take["sourcePath"].startswith("/") for take in snapshot["takes"])

    missing = next(take for take in takes if take["role"] == "image_last")
    assert missing["available"] is False
    assert missing["version"] == 0
    assert shot["availability"]["image_last"] is False


def test_missing_storyboard_and_null_versions_get_stable_placeholders():
    story = import_project(FIXTURES, "story_missing_storyboard")
    assert story["shots"][0]["title"] == "Shot 1"
    assert story["shots"][0]["duration"] == 0
    assert story["shots"][0]["availability"]["video"] is False

    narrative = import_project(FIXTURES, "narrative_null_versions")
    assert [shot["title"] for shot in narrative["shots"]] == ["Null versions", "Missing directory"]
    assert not any(take["available"] for take in narrative["takes"])
    assert narrative["project"]["status"] == "draft"


def test_task_resolution_accepts_root_task_data_and_task_directory(tmp_path):
    task_data = tmp_path / "task_data"
    shutil.copytree(FIXTURES / "ad_complete", task_data / "ad_complete")
    expected = (task_data / "ad_complete").resolve()
    assert resolve_task_path(tmp_path, "ad_complete") == expected
    assert resolve_task_path(task_data, "ad_complete") == expected
    assert resolve_task_path(expected, "ad_complete") == expected


@pytest.mark.parametrize("task_id", ["../ad_complete", "..", ".", "/tmp/ad_complete", "a/b", "a\\b", "x\x00y"])
def test_task_resolution_rejects_traversal_and_unsafe_ids(task_id):
    with pytest.raises((ValueError, FileNotFoundError)):
        resolve_task_path(FIXTURES, task_id)


def test_importer_ignores_mutation_of_previous_result():
    first = import_project(FIXTURES, "ad_complete")
    mutated = copy.deepcopy(first)
    mutated["shots"][0]["title"] = "client mutation"
    assert import_project(FIXTURES, "ad_complete")["shots"][0]["title"] != "client mutation"
