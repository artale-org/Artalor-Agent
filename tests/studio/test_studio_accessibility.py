"""WCAG-oriented keyboard and responsive accessibility audit for Studio v2.

These tests are regression gates for the semantic markup, keyboard contracts,
and final CSS safety layer. Previously tracked owner contracts are now required
to pass so regressions cannot be hidden behind expected failures.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

TEST_DIR = Path(__file__).resolve().parent
if str(TEST_DIR) not in sys.path:
    sys.path.insert(0, str(TEST_DIR))

from test_studio_browser import browser_server  # noqa: E402,F401

VIEWPORTS = ((1920, 1080), (1440, 900), (1280, 800), (1024, 768), (768, 1024))


def _artifact_dir(tmp_path: Path) -> Path:
    target = Path(os.environ.get("ARTALOR_A11Y_DIR", tmp_path / "studio-accessibility"))
    target.mkdir(parents=True, exist_ok=True)
    return target


def _open(page, base_url: str) -> None:
    page.goto(f"{base_url}/studio.html?task_id=ad_complete", wait_until="networkidle")
    page.locator("#studio-loading").wait_for(state="hidden")
    page.locator("#workspace-board [data-node-id]").first.wait_for()


def _audit_snapshot(page) -> dict:
    return page.evaluate(
        """() => {
          const visible = element => {
            const style = getComputedStyle(element);
            const rect = element.getBoundingClientRect();
            return !element.hidden && style.display !== 'none' && style.visibility !== 'hidden' &&
              rect.width > 0 && rect.height > 0 && !element.closest('[hidden], [aria-hidden="true"]');
          };
          const controls = [...document.querySelectorAll('button, a[href], input, textarea, select, summary, [tabindex]')]
            .filter(visible);
          const unlabeled = controls.filter(element => {
            if (element.matches('[aria-hidden="true"], [tabindex="-1"]')) return false;
            const labels = element.labels ? [...element.labels].map(label => label.textContent) : [];
            return !(element.getAttribute('aria-label') || element.getAttribute('aria-labelledby') ||
              element.title || labels.join('').trim() || element.textContent.trim() ||
              (element.tagName === 'A' && element.querySelector('img[alt]')));
          }).map(element => `${element.tagName.toLowerCase()}#${element.id}.${element.className}`);
          return {
            landmarks: {
              main: document.querySelectorAll('main').length,
              nav: document.querySelectorAll('nav').length,
              header: document.querySelectorAll('body > header, body > * > header').length,
              footer: document.querySelectorAll('footer').length,
            },
            visiblePanels: document.querySelectorAll('.workspace-panel.is-active:not([hidden])').length,
            unlabeled,
            liveRegions: [...document.querySelectorAll('[aria-live], [role="status"], [role="alert"]')]
              .map(element => ({id: element.id, role: element.getAttribute('role'), live: element.getAttribute('aria-live')})),
            bodyOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
          };
        }"""
    )


@pytest.mark.parametrize(("width", "height"), VIEWPORTS)
def test_landmarks_labels_live_regions_and_visual_artifact(browser_server, tmp_path, width, height):
    """Audit core WCAG 1.3.1, 2.4.1, 2.4.6, 3.3.2, and 4.1.3 structure."""
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, _ = browser_server
    artifact_dir = _artifact_dir(tmp_path)

    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": width, "height": height})
        page = context.new_page()
        _open(page, base_url)
        audit = _audit_snapshot(page)

        assert audit["landmarks"] == {"main": 1, "nav": 2, "header": 1, "footer": 1}
        assert audit["visiblePanels"] == 1
        assert audit["unlabeled"] == []
        assert any(region["live"] == "assertive" for region in audit["liveRegions"])
        assert any(region["live"] == "polite" or region["role"] == "status" for region in audit["liveRegions"])
        assert audit["bodyOverflow"] <= 0

        screenshot = artifact_dir / f"studio-a11y-{width}x{height}.png"
        page.screenshot(path=screenshot, full_page=True)
        report = {"viewport": [width, height], "screenshot": str(screenshot), **audit}
        (artifact_dir / f"studio-a11y-{width}x{height}.json").write_text(
            json.dumps(report, indent=2), encoding="utf-8"
        )
        context.close()
        browser.close()


@pytest.mark.parametrize(("width", "height"), ((1440, 900), (1024, 768)))
def test_keyboard_board_stage_compose_copilot_and_activity(browser_server, width, height):
    """Exercise the real keyboard paths across all four Studio work areas."""
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, _ = browser_server

    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": width, "height": height})
        page = context.new_page()
        _open(page, base_url)

        # The skip link is first, visible on keyboard focus, and reaches the workspace.
        page.evaluate("document.body.tabIndex = -1; document.body.focus()")
        page.keyboard.press("Tab")
        assert page.locator(".skip-link").evaluate("element => element === document.activeElement")
        page.wait_for_timeout(150)
        assert page.locator(".skip-link").bounding_box()["y"] >= 0
        page.keyboard.press("Enter")
        assert page.locator("#canvas-mount").evaluate("element => element === document.activeElement")

        # Board cards are selectable and movable without a pointing device.
        card = page.locator("#workspace-board [data-node-id]").first
        card.focus()
        before = card.evaluate("element => element.style.transform")
        page.keyboard.press("Enter")
        assert card.get_attribute("aria-selected") == "true"
        page.keyboard.press("Shift+ArrowRight")
        page.wait_for_function(
            "([element, before]) => element.style.transform !== before",
            arg=[card.element_handle(), before],
        )

        # Stage takes are real named buttons and keyboard activation changes selection.
        page.locator("#stage-tab").click()
        takes = page.locator("#workspace-stage [data-take-id]")
        takes.first.wait_for()
        if takes.count() > 1:
            candidate = takes.nth(1)
            candidate.focus()
            page.keyboard.press("Enter")
            page.wait_for_function(
                "element => element.getAttribute('aria-pressed') === 'true'",
                arg=candidate.element_handle(),
            )
        assert page.locator("#workspace-stage .stage-preview[aria-live='polite']").count() == 1

        # Compose exposes a named timeline, clips, zoom, and operable clip selection.
        page.locator("#compose-tab").click()
        scroller = page.locator("#workspace-compose .compose__scroller")
        scroller.wait_for()
        assert "left and right arrows" in scroller.get_attribute("aria-label").lower()
        assert page.get_by_role("slider", name="Timeline zoom").count() == 1
        clip = page.locator("#workspace-compose [data-clip-id]").first
        clip.focus()
        page.keyboard.press("Enter")
        assert clip.get_attribute("aria-pressed") == "true"

        # Copilot controls are labeled, status feedback is live, and native fields work.
        prompt = page.get_by_label("Describe what you want to change")
        prompt.fill("Review the selected shot")
        assert page.locator("#studio-copilot .copilot-feedback[aria-live='polite']").count() == 1
        page.get_by_role("button", name="Ask").click()
        assert page.get_by_role("button", name="Ask").get_attribute("aria-pressed") == "true"

        # Activity opens from the keyboard and exposes its controlled drawer.
        activity_toggle = page.locator("#studio-activity [data-shelf-action='toggle']")
        activity_toggle.focus()
        page.keyboard.press("Enter")
        assert activity_toggle.get_attribute("aria-expanded") == "true"
        assert activity_toggle.get_attribute("aria-controls") == "studio-production-activity"
        assert page.locator("#studio-production-activity").is_visible()

        context.close()
        browser.close()


def test_project_dialog_escape_and_compact_targets_and_motion(browser_server):
    """Check focus restoration, WCAG 2.5.8 sizing, and reduced-motion behavior."""
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, _ = browser_server

    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1024, "height": 768}, reduced_motion="reduce"
        )
        page = context.new_page()
        _open(page, base_url)

        trigger = page.locator(".studio-project-trigger:visible")
        trigger.click()
        dialog = page.locator("#studio-project-menu:not([hidden])")
        assert dialog.count() == 1
        assert trigger.get_attribute("aria-expanded") == "true"
        page.keyboard.press("Escape")
        assert trigger.get_attribute("aria-expanded") == "false"
        assert trigger.evaluate("element => element === document.activeElement")

        # Sample dense controls in every feature. Their compact CSS floor is 32x36.
        selectors = (
            ".canvas-toolbar button:visible",
            ".stage button:visible",
            ".compose button:visible",
            ".copilot button:visible",
            ".production-shelf button:visible",
        )
        for workspace, selector in zip(("board", "stage", "compose", "compose", "compose"), selectors):
            page.locator(f"#{workspace}-tab").click()
            locator = page.locator(selector).first
            if not locator.count():
                continue
            box = locator.bounding_box()
            assert box and box["width"] >= 32 and box["height"] >= 36, (selector, box)
            assert float(locator.evaluate("element => parseFloat(getComputedStyle(element).fontSize)")) >= 12

        motion_offenders = page.evaluate(
            """() => [...document.querySelectorAll('.studio-shell *, .studio-modal *')].flatMap(element => {
              const style = getComputedStyle(element);
              if (style.display === 'none' || style.visibility === 'hidden') return [];
              const durations = value => value.split(',').map(item => parseFloat(item) || 0);
              const animation = Math.max(...durations(style.animationDuration));
              const transition = Math.max(...durations(style.transitionDuration));
              return animation > 0.001 || transition > 0.001
                ? [{tag: element.tagName, className: element.className, animation, transition}] : [];
            }).slice(0, 20)"""
        )
        assert motion_offenders == []
        context.close()
        browser.close()


def test_mobile_copilot_trigger_traps_and_restores_keyboard_focus(browser_server):
    """The narrow layout must keep Copilot reachable without a pointing device."""
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, _ = browser_server

    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 768, "height": 1024})
        _open(page, base_url)

        trigger = page.locator("#mobile-copilot-trigger")
        trigger.focus()
        page.keyboard.press("Enter")
        context = page.locator("#right-context")
        context.wait_for(state="visible")
        assert trigger.get_attribute("aria-expanded") == "true"
        assert context.get_attribute("role") == "dialog"
        assert context.get_attribute("aria-modal") == "true"
        assert context.is_visible()
        page.wait_for_function(
            "element => element.contains(document.activeElement)",
            arg=context.element_handle(),
            timeout=2_000,
        )

        for _ in range(context.locator("button, input, textarea, select, [href]").count() + 2):
            page.keyboard.press("Tab")
        assert context.evaluate("element => element.contains(document.activeElement)")

        page.keyboard.press("Escape")
        assert trigger.get_attribute("aria-expanded") == "false"
        assert context.get_attribute("aria-hidden") == "true"
        assert trigger.evaluate("element => element === document.activeElement")
        browser.close()


def test_forced_colors_preserves_focus_and_selection_cues(browser_server):
    """High Contrast Mode must retain visible focus and non-colour selection cues."""
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, _ = browser_server

    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1024, "height": 768}, forced_colors="active"
        )
        page = context.new_page()
        _open(page, base_url)

        card = page.locator("#workspace-board [data-node-id]").first
        card.focus()
        page.keyboard.press("Enter")
        cues = card.evaluate(
            """element => {
              const style = getComputedStyle(element);
              const marker = getComputedStyle(element, '::after');
              return {
                selected: element.getAttribute('aria-selected'),
                outlineStyle: style.outlineStyle,
                outlineWidth: parseFloat(style.outlineWidth),
                markerContent: marker.content,
                markerBorderStyle: marker.borderStyle,
                markerBorderWidth: parseFloat(marker.borderWidth),
              };
            }"""
        )
        assert cues["selected"] == "true"
        assert cues["outlineStyle"] != "none" and cues["outlineWidth"] >= 2
        assert cues["markerContent"] not in ("none", "normal")
        assert cues["markerBorderStyle"] != "none" and cues["markerBorderWidth"] >= 1
        assert page.evaluate(
            "matchMedia('(forced-colors: active)').matches"
        ), "forced-colors emulation must be active for this contract"

        context.close()
        browser.close()


def test_owner_contract_activity_escape_restores_toggle_focus(browser_server):
    """Activity rerender must retain focus so Escape can close and restore the toggle."""
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, _ = browser_server
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        _open(page, base_url)
        toggle = page.locator("#studio-activity [data-shelf-action='toggle']")
        toggle.focus()
        page.keyboard.press("Enter")
        page.keyboard.press("Escape")
        toggle = page.locator("#studio-activity [data-shelf-action='toggle']")
        assert toggle.get_attribute("aria-expanded") == "false"
        assert toggle.evaluate("element => element === document.activeElement")
        browser.close()


def test_owner_contract_workspace_tabs_use_roving_focus_and_arrow_keys(browser_server):
    """ARIA tabs require one tab stop plus Left/Right/Home/End keyboard movement."""
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, _ = browser_server
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        _open(page, base_url)
        board = page.locator("#board-tab")
        board.focus()
        page.keyboard.press("ArrowRight")
        assert page.locator("#stage-tab").evaluate("element => element === document.activeElement")
        assert page.locator("#stage-tab").get_attribute("aria-selected") == "true"
        browser.close()


def test_owner_contract_project_dialog_traps_tab_focus(browser_server):
    """The chooser must focus search, then cycle Tab until Escape closes it."""
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, _ = browser_server
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1024, "height": 768})
        _open(page, base_url)
        page.locator(".studio-project-trigger:visible").click()
        dialog = page.locator("#studio-project-menu:not([hidden])")
        assert dialog.locator("#studio-project-search").evaluate(
            "element => element === document.activeElement"
        )
        for _ in range(dialog.locator("button, input").count() + 2):
            page.keyboard.press("Tab")
        assert dialog.evaluate("element => element.contains(document.activeElement)")
        browser.close()


def test_owner_contract_stage_takes_support_arrow_selection(browser_server):
    """The take selector needs radio/listbox semantics and roving arrow navigation."""
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, _ = browser_server
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        _open(page, base_url)
        page.locator("#stage-tab").click()
        first = page.locator("#workspace-stage [data-take-id]").first
        first.focus()
        page.keyboard.press("ArrowRight")
        assert page.locator("#workspace-stage [data-take-id]").nth(1).evaluate(
            "element => element === document.activeElement && element.getAttribute('aria-pressed') === 'true'"
        )
        browser.close()


def test_owner_contract_timeline_clips_can_move_and_trim_from_keyboard(browser_server):
    """Selected clips need documented move and edge-trim keyboard commands."""
    playwright = pytest.importorskip("playwright.sync_api")
    base_url, _ = browser_server
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        _open(page, base_url)
        page.locator("#compose-tab").click()
        clip = page.locator("#workspace-compose [data-clip-id]").first
        clip.focus()
        operation_types = lambda: page.evaluate(
            """async () => (await (await fetch('/api/studio/projects/ad_complete/snapshot')).json())
              .editOperations.map(operation => operation.type)"""
        )
        before = operation_types()
        page.keyboard.press("Alt+ArrowRight")
        page.wait_for_timeout(250)
        moved = operation_types()
        assert moved.count("clip.move") > before.count("clip.move")
        page.keyboard.press("Alt+Shift+ArrowRight")
        page.wait_for_timeout(250)
        trimmed = operation_types()
        assert trimmed.count("clip.trim") > moved.count("clip.trim")
        browser.close()
