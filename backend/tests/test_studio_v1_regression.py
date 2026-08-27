"""Smoke tests proving Studio v2 does not regress legacy read routes."""
from __future__ import annotations

import gzip
import shutil
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).with_name("studio_fixtures")
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


@pytest.fixture
def legacy_client(tmp_path):
    import server

    task_id = "ad_creation_langgraph_studio_fixture"
    shutil.copytree(FIXTURES / "ad_complete", tmp_path / task_id)
    server.app.config.update(TESTING=True, UPLOAD_FOLDER=str(tmp_path))
    yield server.app.test_client(), task_id


def test_legacy_routes_remain_registered():
    import server

    rules = {rule.rule for rule in server.app.url_map.iter_rules()}
    for expected in ("/", "/api/projects", "/api/status/<task_id>", "/api/results/<task_id>", "/projects/<path:path>"):
        assert expected in rules
    assert "/api/studio/projects/<task_id>/snapshot" in rules
    assert "/api/studio/projects/<task_id>/commands" in rules


def test_studio_code_assets_have_short_deploy_safe_cache():
    import server

    client = server.app.test_client()
    script = client.get("/studio/app.js")
    stylesheet = client.get("/studio/css/tokens.css")
    shell = client.get("/studio.html")

    for response in (script, stylesheet):
        assert response.status_code == 200
        assert response.cache_control.public is True
        assert response.cache_control.max_age == server.STUDIO_ASSET_CACHE_SECONDS
        assert response.cache_control.must_revalidate is True
        assert response.cache_control.no_cache is None
    assert shell.cache_control.no_cache is True


def test_studio_shell_gzip_preserves_revalidation_etag_and_range_semantics():
    import server

    client = server.app.test_client()
    plain = client.get("/studio.html")
    compressed = client.get("/studio.html", headers={"Accept-Encoding": "gzip"})
    partial = client.get(
        "/studio.html",
        headers={"Accept-Encoding": "gzip", "Range": "bytes=0-99"},
    )
    legacy_home = client.get("/", headers={"Accept-Encoding": "gzip"})

    assert compressed.headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(compressed.data) == plain.data
    assert len(compressed.data) < len(plain.data)
    assert compressed.cache_control.no_cache is True
    assert compressed.headers["Vary"] == "Accept-Encoding"
    assert compressed.headers["ETag"] == plain.headers["ETag"]
    assert partial.status_code == 206
    assert partial.headers.get("Content-Encoding") is None
    assert partial.headers["Content-Range"].startswith("bytes 0-99/")
    assert legacy_home.headers.get("Content-Encoding") is None


def test_studio_text_gzip_is_negotiated_and_scoped(legacy_client):
    import server

    client, task_id = legacy_client

    plain_script = client.get("/studio/app.js")
    gzip_script = client.get("/studio/app.js", headers={"Accept-Encoding": "gzip"})
    with server.app.test_request_context(
        f"/api/studio/projects/{task_id}/snapshot",
        headers={"Accept-Encoding": "gzip"},
    ):
        snapshot_response = server.app.response_class(
            b'{"shots":[' + (b'{"id":"shot"},' * 200) + b'{}]}',
            mimetype="application/json",
        )
        gzip_snapshot = server.compress_studio_text(snapshot_response)
    legacy_json = client.get("/api/projects", headers={"Accept-Encoding": "gzip"})
    media = client.get(
        f"/projects/{task_id}/sub_video_0/video_v1.mp4",
        headers={"Accept-Encoding": "gzip"},
    )

    assert plain_script.headers.get("Content-Encoding") is None
    assert plain_script.headers.get("Vary") == "Accept-Encoding"
    assert gzip_script.headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(gzip_script.data) == plain_script.data
    assert len(gzip_script.data) < len(plain_script.data)
    assert gzip_snapshot.headers["Content-Encoding"] == "gzip"
    assert gzip_snapshot.headers.get("Vary") == "Accept-Encoding"
    assert gzip.decompress(gzip_snapshot.data).startswith(b"{")
    assert legacy_json.headers.get("Content-Encoding") is None
    assert media.headers.get("Content-Encoding") is None
    assert media.data == b"synthetic-mp4-v1\n"


def test_legacy_project_listing_status_results_and_media_read(legacy_client):
    client, task_id = legacy_client

    listing = client.get("/api/projects")
    assert listing.status_code == 200
    projects = listing.get_json()["projects"]
    assert [project["id"] for project in projects] == [task_id]
    assert projects[0]["workflow_type"] == "ad"

    status = client.get(f"/api/status/{task_id}")
    assert status.status_code in {200, 202}
    assert status.get_json()["status"] in {"complete", "pending"}

    results = client.get(f"/api/results/{task_id}")
    assert results.status_code == 200
    payload = results.get_json()
    assert isinstance(payload, dict)
    assert "sub_video_0" in payload["structure"]

    media = client.get(f"/projects/{task_id}/sub_video_0/video_v1.mp4")
    assert media.status_code == 200
    assert media.data == b"synthetic-mp4-v1\n"


def test_legacy_unknown_result_stays_404(legacy_client):
    client, _ = legacy_client
    response = client.get("/api/results/not-a-real-task")
    assert response.status_code == 404
