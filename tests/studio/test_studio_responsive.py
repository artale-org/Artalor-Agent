"""Responsive and accessibility guardrails for the cross-feature Studio shell."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

TEST_DIR = Path(__file__).resolve().parent
if str(TEST_DIR) not in sys.path:
    sys.path.insert(0, str(TEST_DIR))

from test_studio_browser import browser_server  # noqa: E402,F401

VIEWPORTS = (
    (1920, 1080),
    (1440, 900),
    (1280, 800),
    (1024, 768),
    (768, 1024),
)


def _screenshot_dir(tmp_path: Path) -> Path:
    target = Path(os.environ.get("ARTALOR_SCREENSHOT_DIR", tmp_path / "studio-responsive-screenshots"))
    target.mkdir(parents=True, exist_ok=True)
    return target


def _open_studio(page, base_url: str) -> None:
    page.goto(f"{base_url}/studio.html?task_id=ad_complete", wait_until="networkidle")
    if os.environ.get("ARTALOR_INJECT_POLISH_FOR_VALIDATION") == "1":
        page.evaluate(
            """() => new Promise((resolve, reject) => {
              const link = document.createElement('link');
              link.rel = 'stylesheet';
              link.href = 'studio/css/polish.css';
              link.onload = resolve;
              link.onerror = reject;
              document.head.append(link);
            })"""
        )
    page.locator("#studio-loading").wait_for(state="hidden")
    page.locator(".workspace-panel.is-active").wait_for(state="visible")


def _severe_overflow(page) -> list[dict]:
    return page.evaluate(
        """
        () => {
          const viewportWidth = document.documentElement.clientWidth;
          const viewportHeight = document.documentElement.clientHeight;
          const allowance = Math.max(64, viewportWidth * 0.25);
          return [...document.querySelectorAll('body *')].flatMap((element) => {
            const style = getComputedStyle(element);
            const rect = element.getBoundingClientRect();
            if (
              style.display === 'none' || style.visibility === 'hidden' ||
              element.hidden || element.closest('[hidden], [aria-hidden="true"]') ||
              element.closest('[data-panel-state="closed"]') ||
              rect.width === 0 || rect.height === 0
            ) return [];
            const severeHorizontal = rect.width > viewportWidth + allowance ||
              rect.right > viewportWidth + allowance || rect.left < -allowance;
            const severeVertical = rect.height > viewportHeight * 3;
            if (!severeHorizontal && !severeVertical) return [];
            return [{
              tag: element.tagName.toLowerCase(),
              id: element.id,
              className: typeof element.className === 'string' ? element.className : '',
              rect: {left: rect.left, right: rect.right, width: rect.width, height: rect.height},
            }];
          }).slice(0, 12);
        }
        """
    )


@pytest.mark.parametrize(("width", "height"), VIEWPORTS)
def test_studio_contains_each_supported_viewport(browser_server, tmp_path, width, height):
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, _ = browser_server

    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": width, "height": height})
        page = context.new_page()
        _open_studio(page, base_url)

        assert page.locator('link[href="studio/css/polish.css"]').count() == 1, (
            "studio/css/polish.css must be linked after the feature styles"
        )
        dimensions = page.evaluate(
            """() => ({
              bodyScroll: document.body.scrollWidth,
              bodyClient: document.body.clientWidth,
              rootScroll: document.documentElement.scrollWidth,
              rootClient: document.documentElement.clientWidth,
            })"""
        )
        assert dimensions["bodyScroll"] <= dimensions["bodyClient"]
        assert dimensions["rootScroll"] <= dimensions["rootClient"]
        assert page.locator(".workspace-panel:visible").count() == 1
        assert _severe_overflow(page) == []

        page.screenshot(
            path=_screenshot_dir(tmp_path) / f"studio-{width}x{height}.png",
            full_page=True,
        )
        context.close()
        browser.close()


def test_keyboard_focus_indicator_and_reduced_motion(browser_server):
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, _ = browser_server

    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1024, "height": 768},
            reduced_motion="reduce",
        )
        page = context.new_page()
        _open_studio(page, base_url)

        page.keyboard.press("Tab")
        focus = page.evaluate(
            """() => {
              const element = document.activeElement;
              const style = getComputedStyle(element);
              return {
                tag: element?.tagName,
                outlineStyle: style.outlineStyle,
                outlineWidth: parseFloat(style.outlineWidth),
                boxShadow: style.boxShadow,
              };
            }"""
        )
        assert focus["tag"] not in (None, "BODY")
        assert (
            focus["outlineWidth"] >= 2 and focus["outlineStyle"] != "none"
        ) or focus["boxShadow"] != "none"

        skeleton = page.locator(".skeleton").first
        skeleton.wait_for(state="attached")
        motion = skeleton.evaluate(
            """element => {
              const style = getComputedStyle(element);
              return {
                animationDuration: parseFloat(style.animationDuration) || 0,
                animationIterations: style.animationIterationCount,
                transitionDuration: parseFloat(style.transitionDuration) || 0,
              };
            }"""
        )
        assert motion["animationDuration"] <= 0.001
        assert motion["animationIterations"] in ("1", "0")
        assert motion["transitionDuration"] <= 0.001

        context.close()
        browser.close()
