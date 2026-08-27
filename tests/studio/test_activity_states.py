"""Regression coverage for the Studio production activity shelf."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

TEST_DIR = Path(__file__).resolve().parent
if str(TEST_DIR) not in sys.path:
    sys.path.insert(0, str(TEST_DIR))

from test_studio_browser import browser_server  # noqa: E402,F401


def test_activity_summary_distinguishes_idle_running_complete_and_error(browser_server):
    """The authoritative progress feed must never present an idle workflow as running."""
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, _ = browser_server
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(f"{base_url}/studio.html?task_id=ad_complete", wait_until="networkidle")
        page.locator("#studio-loading").wait_for(state="hidden")
        page.locator("#studio-activity .production-shelf").wait_for()

        states = (
            ({"status": "idle", "percent": 38}, "idle", "Idle", "Ready to continue"),
            ({"status": "in_progress", "percent": 42, "stage_label": "Rendering shots"}, "running", "Running", "Rendering shots"),
            ({"status": "complete", "percent": 100}, "complete", "Complete", "All jobs finished"),
            ({"status": "error", "percent": 42}, "error", "Attention", "Job needs attention"),
        )
        for progress, status, label, stage in states:
            page.evaluate(
                "progress => document.dispatchEvent(new CustomEvent('studio:progress', {detail: {taskId: 'ad_complete', progress}}))",
                progress,
            )
            shelf = page.locator("#studio-activity .production-shelf")
            assert shelf.get_attribute("data-status") == status
            assert shelf.locator(".production-summary-chip").text_content() == label
            assert stage in shelf.locator(".production-progress__labels").inner_text()

        browser.close()
