"""Playwright Studio v2 offline flow against a temporary task_data server."""
from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from flask import Flask, jsonify, send_from_directory
from werkzeug.serving import make_server

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"
FRONTEND = REPO / "frontend"
FIXTURES = BACKEND / "tests" / "studio_fixtures"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from studio.routes import create_studio_blueprint


class QuietServer(threading.Thread):
    def __init__(self, app):
        super().__init__(daemon=True)
        self.server = make_server("127.0.0.1", 0, app, threaded=True)
        self.port = self.server.server_port

    def run(self):
        self.server.serve_forever()

    def close(self):
        self.server.shutdown()
        self.join(timeout=5)


def create_offline_app(task_data: Path):
    app = Flask(__name__, static_folder=None)
    app.config.update(TESTING=False)
    app.register_blueprint(create_studio_blueprint(str(task_data)))

    @app.get("/")
    @app.get("/studio.html")
    def studio_page():
        return send_from_directory(FRONTEND, "studio.html")

    @app.get("/studio/<path:path>")
    def studio_assets(path):
        return send_from_directory(FRONTEND / "studio", path)

    @app.get("/projects/<task_id>/<path:path>")
    def project_asset(task_id, path):
        return send_from_directory(task_data / task_id, path)

    @app.get("/api/projects")
    def projects():
        values = []
        for path in sorted(item for item in task_data.iterdir() if item.is_dir()):
            values.append({"id": path.name, "task_id": path.name, "name": path.name, "workflow_type": path.name.split("_", 1)[0]})
        return jsonify({"projects": values})

    @app.get("/api/progress/<task_id>")
    def progress(task_id):
        return jsonify({"task_id": task_id, "status": "complete", "progress": 100})

    return app


@pytest.fixture
def browser_server(tmp_path):
    task_data = tmp_path / "task_data"
    task_data.mkdir()
    for source in FIXTURES.iterdir():
        if source.is_dir():
            shutil.copytree(source, task_data / source.name)
    server = QuietServer(create_offline_app(task_data))
    server.start()
    yield f"http://127.0.0.1:{server.port}", task_data
    server.close()


def _snapshot(request_context, base_url, task="ad_complete"):
    response = request_context.get(f"{base_url}/api/studio/projects/{task}/snapshot")
    assert response.ok, response.text()
    return response.json()


def test_full_studio_flow_persists_without_console_or_network_errors(browser_server):
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, task_data = browser_server
    console_errors = []
    page_errors = []
    failed_requests = []

    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1600, "height": 1000})
        page = context.new_page()
        page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on("requestfailed", lambda request: failed_requests.append(f"{request.method} {request.url}: {request.failure}"))

        page.goto(f"{base_url}/studio.html?task_id=ad_complete", wait_until="networkidle")
        page.locator("#studio-loading").wait_for(state="hidden")
        page.locator("#studio-project-select select").wait_for()
        assert page.locator("#studio-project-select select").input_value() in {"", "ad_complete"}
        page.locator("[data-entity-kind='shot']").first.wait_for()

        # Project selection and selection synchronisation across Board/Stage/Compose.
        page.locator("#studio-project-select select").select_option("ad_complete")
        page.locator("[data-entity-kind='shot']").nth(1).click()
        selected_shot_id = page.locator("[data-entity-kind='shot']").nth(1).get_attribute("data-entity-id")
        page.locator("[data-workspace='stage']").click()
        page.locator("#workspace-stage [data-take-id]").first.wait_for()
        assert selected_shot_id in page.locator("#studio-inspector").inner_text()
        page.locator("#workspace-stage [data-take-id]").first.click()

        page.locator("[data-workspace='compose']").click()
        clip = page.locator("#workspace-compose [data-clip-id]").first
        clip.wait_for()
        clip_id = clip.get_attribute("data-clip-id")
        box = clip.bounding_box()
        assert box
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] / 2 + 70, box["y"] + box["height"] / 2, steps=8)
        page.mouse.up()
        page.wait_for_timeout(300)
        # Trim using the explicit right handle rather than relying on edge hit-testing.
        handle = clip.locator(".compose-clip__handle--right")
        handle_box = handle.bounding_box()
        assert handle_box
        origin_x = handle_box["x"] + handle_box["width"] / 2
        origin_y = handle_box["y"] + handle_box["height"] / 2
        handle.dispatch_event("pointerdown", {"button": 0, "buttons": 1, "pointerId": 41, "clientX": origin_x, "clientY": origin_y})
        page.evaluate("([x, y]) => document.dispatchEvent(new PointerEvent('pointermove', {bubbles: true, buttons: 1, pointerId: 41, clientX: x, clientY: y}))", [origin_x - 30, origin_y])
        page.evaluate("([x, y]) => document.dispatchEvent(new PointerEvent('pointerup', {bubbles: true, button: 0, pointerId: 41, clientX: x, clientY: y}))", [origin_x - 30, origin_y])

        # Canvas move.
        page.locator("[data-workspace='board']").click()
        card = page.locator("#workspace-board [data-node-id]").first
        card.wait_for()
        card_box = card.bounding_box()
        page.mouse.move(card_box["x"] + 30, card_box["y"] + 30)
        page.mouse.down()
        page.mouse.move(card_box["x"] + 110, card_box["y"] + 75, steps=8)
        page.mouse.up()

        # Deterministic local Copilot plan/review/apply, then activity visibility.
        page.locator("#copilot-prompt").fill("Move the selected shot to 12 seconds")
        page.get_by_role("button", name="Create review draft").click()
        page.get_by_role("button", name="Apply selected").wait_for()
        page.get_by_role("button", name="Apply selected").click()
        page.locator("#studio-activity").click()
        page.wait_for_timeout(500)

        before_reload = _snapshot(context.request, base_url)
        assert before_reload["revision"] >= 6
        operation_types = [operation["type"] for operation in before_reload["editOperations"]]
        for required in ("take.select", "clip.move", "clip.trim", "canvas.node.move", "agent_run.create", "agent_run.apply"):
            assert required in operation_types
        assert before_reload["activity"]
        assert any(run["status"] == "applied" for run in before_reload["agentRuns"])
        assert any(item["id"] == clip_id for comp in before_reload["compositions"] for track in comp["tracks"] for item in track["clips"])

        page.reload(wait_until="networkidle")
        page.locator("#studio-loading").wait_for(state="hidden")
        after_reload = _snapshot(context.request, base_url)
        assert after_reload == before_reload
        assert (task_data / "ad_complete" / ".studio" / "studio.json").is_file()

        context.close()
        browser.close()

    ignored_console = [message for message in console_errors if "favicon.ico" not in message]
    ignored_network = [message for message in failed_requests if "favicon.ico" not in message]
    assert page_errors == []
    assert ignored_console == []
    assert ignored_network == []
