"""Offline Flask-client validation of the revisioned Studio v2 API."""
from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path

import pytest
from flask import Flask

BACKEND = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).with_name("studio_fixtures")
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from studio.routes import create_studio_blueprint
from studio.store import read_overlay


@pytest.fixture
def studio_root(tmp_path):
    for source in FIXTURES.iterdir():
        if source.is_dir():
            shutil.copytree(source, tmp_path / source.name)
    return tmp_path


@pytest.fixture
def client(studio_root):
    app = Flask(__name__)
    app.config.update(TESTING=True)
    app.register_blueprint(create_studio_blueprint(str(studio_root)))
    return app.test_client()


def _snapshot(client, task_id="ad_complete"):
    response = client.get(f"/api/studio/projects/{task_id}/snapshot")
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def _command(client, revision, command, request_id):
    return client.post(
        "/api/studio/projects/ad_complete/commands",
        json={"requestId": request_id, "expectedRevision": revision, "command": command},
    )


def _all_clips(snapshot):
    return [clip for comp in snapshot["compositions"] for track in comp["tracks"] for clip in track["clips"]]


def test_snapshot_get_is_read_only_and_missing_project_is_404(client, studio_root):
    snapshot = _snapshot(client)
    assert snapshot["revision"] == 0
    assert snapshot["project"]["taskId"] == "ad_complete"
    assert not (studio_root / "ad_complete" / ".studio").exists()

    missing = client.get("/api/studio/projects/does-not-exist/snapshot")
    assert missing.status_code == 404
    assert missing.get_json()["error"]["code"] == "project_not_found"


def test_revision_idempotency_conflicts_and_reload_persistence(client, studio_root):
    baseline = _snapshot(client)
    node = baseline["canvas"]["nodes"][0]
    body = {"type": "canvas.node.move", "payload": {"nodeId": node["id"], "x": 321, "y": 654}}

    first = _command(client, 0, body, "move-one")
    assert first.status_code == 200
    result = first.get_json()
    assert result["revision"] == 1
    assert result["operation"]["revision"] == 1
    moved = next(item for item in result["snapshot"]["canvas"]["nodes"] if item["id"] == node["id"])
    assert (moved["x"], moved["y"]) == (321, 654)

    retry = _command(client, 0, body, "move-one")
    assert retry.status_code == 200
    assert retry.get_json()["operation"]["id"] == result["operation"]["id"]
    assert retry.get_json()["revision"] == 1

    stale = _command(client, 0, {"type": "canvas.layout.reset", "payload": {}}, "stale")
    assert stale.status_code == 409
    assert stale.get_json()["error"]["code"] == "revision_conflict"

    reused = _command(client, 1, {"type": "canvas.layout.reset", "payload": {}}, "move-one")
    assert reused.status_code == 409
    assert reused.get_json()["error"]["code"] == "request_id_conflict"

    reloaded = _snapshot(client)
    persisted = next(item for item in reloaded["canvas"]["nodes"] if item["id"] == node["id"])
    assert reloaded["revision"] == 1
    assert (persisted["x"], persisted["y"]) == (321, 654)
    overlay = read_overlay(studio_root / "ad_complete")
    assert overlay["revision"] == 1
    assert len(overlay["operations"]) == 1


def test_take_clip_and_copilot_plan_review_apply(client):
    snapshot = _snapshot(client)
    shot = snapshot["shots"][0]
    alternatives = [take for take in snapshot["takes"] if take["shotId"] == shot["id"] and take["role"] == "video"]
    assert len(alternatives) >= 2
    target_take = alternatives[0]
    clip = next(item for item in _all_clips(snapshot) if item["shotId"] == shot["id"])

    selected = _command(client, 0, {"type": "take.select", "payload": {"shotId": shot["id"], "takeId": target_take["id"]}}, "select")
    assert selected.status_code == 200, selected.get_json()
    snapshot = selected.get_json()["snapshot"]
    selected_shot = next(item for item in snapshot["shots"] if item["id"] == shot["id"])
    assert selected_shot["activeTakeIds"][target_take["role"]] == target_take["id"]

    moved = _command(client, 1, {"type": "clip.move", "payload": {"clipId": clip["id"], "start": 1.25}}, "clip-move")
    assert moved.status_code == 200, moved.get_json()
    trimmed = _command(client, 2, {"type": "clip.trim", "payload": {"clipId": clip["id"], "sourceIn": 0.25, "sourceOut": 3.25, "duration": 3}}, "clip-trim")
    assert trimmed.status_code == 200, trimmed.get_json()

    run = {
        "id": "agent-run-offline",
        "prompt": "Move the selected shot without calling a provider",
        "status": "planned",
        "proposedOperations": [{
            "id": "proposal-one",
            "type": "canvas.node.move",
            "payload": {"nodeId": snapshot["canvas"]["nodes"][0]["id"], "x": 77, "y": 88},
        }],
    }
    planned = _command(client, 3, {"type": "agent_run.create", "payload": {"run": run}}, "plan")
    assert planned.status_code == 200, planned.get_json()
    assert planned.get_json()["snapshot"]["agentRuns"][0]["status"] == "planned"

    applied = _command(client, 4, {"type": "agent_run.apply", "payload": {"agentRunId": run["id"]}}, "apply")
    assert applied.status_code == 200, applied.get_json()
    final = applied.get_json()["snapshot"]
    assert final["revision"] == 5
    assert final["agentRuns"][0]["status"] == "applied"
    assert final["canvas"]["nodes"][0]["x"] == 77
    assert [event["revision"] for event in final["activity"]] == [1, 2, 3, 4, 5]


def test_validation_traversal_and_source_files_unchanged(client, studio_root):
    task = studio_root / "ad_complete"
    source_before = {p.relative_to(task): p.read_bytes() for p in task.rglob("*") if p.is_file()}
    bad_requests = [
        ({}, 400),
        ({"requestId": "x", "expectedRevision": 0, "command": {"type": "unknown", "payload": {}}}, 400),
        ({"requestId": "x", "expectedRevision": 0, "command": {"type": "canvas.node.move", "payload": {"nodeId": "missing", "x": 0, "y": 0}}}, 404),
    ]
    for payload, status in bad_requests:
        response = client.post("/api/studio/projects/ad_complete/commands", json=payload)
        assert response.status_code == status

    for path in ("../ad_complete", "%2e%2e%2fad_complete", "%2Ftmp"):
        response = client.get(f"/api/studio/projects/{path}/snapshot", follow_redirects=True)
        assert response.status_code in {400, 404}

    source_after = {p.relative_to(task): p.read_bytes() for p in task.rglob("*") if p.is_file() and ".studio" not in p.parts}
    assert source_after == source_before


def test_failed_atomic_replace_leaves_no_partial_overlay(client, studio_root, monkeypatch):
    import studio.store as store

    def fail_replace(_source, _destination):
        raise OSError("synthetic replace failure")

    monkeypatch.setattr(store.os, "replace", fail_replace)
    snapshot = _snapshot(client)
    node = snapshot["canvas"]["nodes"][0]
    response = _command(client, 0, {"type": "canvas.node.move", "payload": {"nodeId": node["id"], "x": 5, "y": 6}}, "atomic")
    assert response.status_code == 500
    studio_dir = studio_root / "ad_complete" / ".studio"
    assert not (studio_dir / "studio.json").exists()
    assert list(studio_dir.glob("*.tmp")) == []
