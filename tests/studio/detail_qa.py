#!/usr/bin/env python3
"""Independent Studio v2 release-detail QA and evidence capture.

The live portion is read-only: it switches projects, selects existing UI entities,
and captures screenshots/DOM metrics without submitting commands. Command replay
and reload persistence are exercised by the temporary-data offline validation.
All generated evidence is written beneath /tmp by default.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

REPO = Path(__file__).resolve().parents[2]
DEFAULT_TASK = "narrative_video_langgraph_20260723231312"
DEFAULT_LARGE_TASK = "narrative_video_langgraph_20260723082941"
DEFAULT_URL = f"http://[::1]:9008/studio.html?task_id={DEFAULT_TASK}"
VIEWPORTS = ((1920, 1080), (1440, 900), (1280, 800), (1024, 768))
WORKSPACES = ("board", "stage", "compose")
CRITICAL_TYPES = {"document", "stylesheet", "script", "xhr", "fetch", "image", "media", "font"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--large-project", default=DEFAULT_LARGE_TASK)
    parser.add_argument("--label", default="detail-final")
    parser.add_argument("--output-dir", type=Path, default=Path("/tmp/artalor-v2-detail"))
    parser.add_argument("--report", type=Path)
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--skip-offline", action="store_true", help="Skip validate_studio.py (not for release sign-off)")
    return parser.parse_args()


def task_url(url: str, task_id: str) -> str:
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    query["task_id"] = [task_id]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query, doseq=True), parts.fragment))


def run_offline_validation() -> dict[str, Any]:
    started = time.perf_counter()
    env = os.environ.copy()
    result = subprocess.run(
        [sys.executable, str(REPO / "tests/studio/validate_studio.py")],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    return {
        "command": f"{sys.executable} tests/studio/validate_studio.py",
        "returncode": result.returncode,
        "durationMs": round((time.perf_counter() - started) * 1000, 2),
        "stdout": result.stdout[-4000:],
        "stderr": result.stderr[-4000:],
    }


def wait_ready(page) -> None:
    page.locator("#studio-loading").wait_for(state="hidden", timeout=20_000)
    page.locator(".workspace-panel.is-active").wait_for(state="visible", timeout=10_000)
    page.locator("#studio-toast").wait_for(state="hidden", timeout=10_000)
    page.wait_for_timeout(250)


def select_project(page, task_id: str) -> None:
    legacy = page.locator("#studio-project-select select")
    if legacy.count():
        legacy.select_option(task_id)
    else:
        trigger = page.locator("#studio-project-select .studio-project-trigger")
        trigger.click()
        option = page.locator(f"#studio-project-select [data-project-id='{task_id}']")
        option.wait_for(state="visible")
        # The compact picker can render a valid option outside its clipped scroll
        # viewport; dispatching the native click still exercises its handler.
        option.evaluate("node => node.click()")
    wait_ready(page)


def select_workspace(page, workspace: str) -> float:
    started = time.perf_counter()
    page.locator(f"button[data-workspace='{workspace}']").click()
    page.locator(f"#workspace-{workspace}").wait_for(state="visible")
    content = {
        "board": "#workspace-board [data-node-id]",
        "stage": "#workspace-stage [data-take-id]",
        "compose": "#workspace-compose [data-clip-id]",
    }[workspace]
    page.locator(content).first.wait_for(state="visible", timeout=10_000)
    interactive_ms = round((time.perf_counter() - started) * 1000, 2)
    # Media decoding and responsive layout settle after feature mount. Capture the
    # painted state rather than the brief empty panel between workspace renders.
    page.wait_for_timeout(350)
    return interactive_ms


def audit_dom(page) -> dict[str, Any]:
    return page.evaluate(
        """() => {
          const visible = node => {
            const s = getComputedStyle(node), r = node.getBoundingClientRect();
            return !node.hidden && s.display !== 'none' && s.visibility !== 'hidden' &&
              Number(s.opacity) > 0 && r.width > 0 && r.height > 0 &&
              r.right > 0 && r.bottom > 0 && r.left < innerWidth && r.top < innerHeight;
          };
          const label = node => (node.getAttribute('aria-label') || node.getAttribute('title') ||
            (node.labels && [...node.labels].map(item => item.innerText).join(' ')) ||
            node.innerText || node.value || '').replace(/\s+/g, ' ').trim();
          const controls = [...document.querySelectorAll('button, a[href], input, textarea, select, [role="button"], [tabindex]')]
            .filter(visible).filter(node => !node.disabled && node.getAttribute('tabindex') !== '-1');
          const smallTargets = controls.flatMap(node => {
            const r = node.getBoundingClientRect();
            if (r.width >= 24 && r.height >= 24) return [];
            return [{tag: node.tagName.toLowerCase(), id: node.id, className: String(node.className).slice(0, 100),
              label: label(node).slice(0, 80), width: Number(r.width.toFixed(1)), height: Number(r.height.toFixed(1))}];
          }).slice(0, 30);
          const unlabeled = controls.filter(node => !label(node)).map(node => ({tag: node.tagName.toLowerCase(),
            id: node.id, className: String(node.className).slice(0, 100)})).slice(0, 30);
          const ids = [...document.querySelectorAll('[id]')].map(node => node.id);
          const duplicates = [...new Set(ids.filter((id, index) => ids.indexOf(id) !== index))];
          const media = [...document.querySelectorAll('img, video, audio')].filter(visible).map(node => ({
            tag: node.tagName.toLowerCase(), src: node.currentSrc || node.src || '',
            ready: node.tagName === 'IMG' ? node.complete && node.naturalWidth > 0 : node.readyState >= 1,
            width: Number(node.getBoundingClientRect().width.toFixed(1)),
            height: Number(node.getBoundingClientRect().height.toFixed(1)),
          }));
          const nav = performance.getEntriesByType('navigation')[0];
          const resources = performance.getEntriesByType('resource');
          return {
            viewport: {width: innerWidth, height: innerHeight},
            domNodes: document.getElementsByTagName('*').length,
            interactiveControls: controls.length,
            unlabeledControls: unlabeled,
            duplicateIds: duplicates,
            smallTargets,
            bodyHorizontalOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
            media,
            performance: nav ? {
              responseMs: Number((nav.responseEnd - nav.requestStart).toFixed(2)),
              domInteractiveMs: Number((nav.domInteractive - nav.startTime).toFixed(2)),
              domContentLoadedMs: Number((nav.domContentLoadedEventEnd - nav.startTime).toFixed(2)),
              loadMs: Number((nav.loadEventEnd - nav.startTime).toFixed(2)),
              resourceCount: resources.length,
              transferBytes: resources.reduce((sum, item) => sum + (item.transferSize || 0), 0),
            } : null,
          };
        }"""
    )


def check_focus(page) -> dict[str, Any]:
    page.locator("body").click(position={"x": 2, "y": 2})
    page.keyboard.press("Tab")
    return page.evaluate(
        """() => {
          const node = document.activeElement, s = getComputedStyle(node);
          return {tag: node?.tagName || null, id: node?.id || '',
            label: node?.getAttribute('aria-label') || node?.innerText?.trim() || '',
            outlineStyle: s.outlineStyle, outlineWidth: parseFloat(s.outlineWidth) || 0,
            boxShadow: s.boxShadow,
            visibleIndicator: (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) >= 2) || s.boxShadow !== 'none'};
        }"""
    )


def capture(page, path: Path) -> str:
    page.screenshot(path=str(path), full_page=False)
    return str(path)


def main() -> int:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report_path = args.report or args.output_dir / f"artalor-studio-v2-{args.label}-report.json"
    offline = {"skipped": True} if args.skip_offline else run_offline_validation()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        print(f"Playwright is required: {error}", file=sys.stderr)
        return 2

    captures: list[dict[str, Any]] = []
    interactions: list[dict[str, Any]] = []
    errors: dict[str, list[Any]] = {"console": [], "page": [], "request": [], "http": []}
    switch_times: list[float] = []
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=not args.headed)
        context = browser.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1, reduced_motion="reduce")
        page = context.new_page()
        page.on("console", lambda message: errors["console"].append(message.text) if message.type == "error" and "favicon.ico" not in message.text else None)
        page.on("pageerror", lambda error: errors["page"].append(str(error)))
        page.on("requestfailed", lambda request: errors["request"].append({"type": request.resource_type, "url": request.url, "failure": request.failure}) if request.resource_type in CRITICAL_TYPES and "favicon.ico" not in request.url else None)
        page.on("response", lambda response: errors["http"].append({"status": response.status, "type": response.request.resource_type, "url": response.url}) if response.status >= 400 and response.request.resource_type in CRITICAL_TYPES and "favicon.ico" not in response.url else None)

        page.goto(args.url, wait_until="networkidle", timeout=30_000)
        wait_ready(page)
        requested_task = parse_qs(urlsplit(args.url).query).get("task_id", [DEFAULT_TASK])[0]
        focus = check_focus(page)

        # Required steady-state workspace matrix.
        for width, height in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": height})
            for workspace in WORKSPACES:
                switch_times.append(select_workspace(page, workspace))
                path = args.output_dir / f"artalor-studio-v2-{args.label}-{workspace}-{width}x{height}.png"
                captures.append({"workspace": workspace, "viewport": f"{width}x{height}", "screenshot": capture(page, path), "dom": audit_dom(page)})

        # Project picker, selected entity, and focused-control interaction evidence.
        page.set_viewport_size({"width": 1920, "height": 1080})
        select_workspace(page, "board")
        trigger = page.locator("#studio-project-select .studio-project-trigger")
        if trigger.count():
            trigger.click()
            page.locator("#studio-project-select [data-project-id]").first.wait_for(state="visible")
            interactions.append({"state": "project-picker-open", "screenshot": capture(page, args.output_dir / f"artalor-studio-v2-{args.label}-project-picker.png")})
            page.keyboard.press("Escape")
        card = page.locator("#workspace-board [data-entity-kind='shot'], #workspace-board [data-node-id]").first
        card.click()
        card.focus()
        interactions.append({"state": "board-selection-focus", "screenshot": capture(page, args.output_dir / f"artalor-studio-v2-{args.label}-board-selection-focus.png")})
        select_workspace(page, "stage")
        take = page.locator("#workspace-stage [data-take-id].is-active").first
        if not take.count():
            take = page.locator("#workspace-stage [data-take-id]").first
        take.focus()
        interactions.append({"state": "stage-take-selected-focus", "screenshot": capture(page, args.output_dir / f"artalor-studio-v2-{args.label}-stage-take-selected-focus.png")})
        select_workspace(page, "compose")
        clip = page.locator("#workspace-compose [data-clip-id]").first
        clip.click()
        interactions.append({"state": "compose-clip-selected", "screenshot": capture(page, args.output_dir / f"artalor-studio-v2-{args.label}-compose-clip-selected.png")})

        # Switch to a 40-shot project and prove dense-board containment at wide and compact widths.
        select_project(page, args.large_project)
        large_count = page.locator("#workspace-board [data-entity-kind='shot'], #workspace-board [data-node-id]").count()
        for width, height in ((1920, 1080), (1024, 768)):
            page.set_viewport_size({"width": width, "height": height})
            select_workspace(page, "board")
            interactions.append({"state": "40-shot-board", "viewport": f"{width}x{height}", "shotNodes": large_count,
                "screenshot": capture(page, args.output_dir / f"artalor-studio-v2-{args.label}-board-40-shot-{width}x{height}.png"), "dom": audit_dom(page)})

        # Restore the release project and verify selection actually changed both ways.
        select_project(page, requested_task)
        restored_count = page.locator("#workspace-board [data-entity-kind='shot'], #workspace-board [data-node-id]").count()
        final_dom = audit_dom(page)
        context.close()
        browser.close()

    errors = {key: list({json.dumps(item, sort_keys=True, ensure_ascii=False): item for item in values}.values()) for key, values in errors.items()}
    failures: list[str] = []
    if offline.get("returncode", 0) != 0:
        failures.append("offline validate_studio failed")
    # Chromium aborts an in-flight video range request when switching workspace
    # or project. That is expected cancellation, not a failed media load.
    unexpected_requests = [item for item in errors["request"] if not (item["type"] == "media" and item["failure"] == "net::ERR_ABORTED")]
    if errors["page"] or unexpected_requests or errors["http"]:
        failures.append(f"browser/media/request errors: page={errors['page']}, request={unexpected_requests}, http={errors['http']}")
    unexpected_console = [item for item in errors["console"] if "Failed to load resource" not in item]
    if unexpected_console:
        failures.append(f"console errors: {unexpected_console}")
    if not focus.get("visibleIndicator"):
        failures.append(f"keyboard focus indicator missing: {focus}")
    if large_count < 40:
        failures.append(f"large-project gate expected >=40 board nodes, got {large_count}")
    if restored_count < 1:
        failures.append("project restore gate returned an empty Board")
    for item in captures:
        dom = item["dom"]
        label = f"{item['workspace']}@{item['viewport']}"
        if dom["bodyHorizontalOverflow"]:
            failures.append(f"{label}: horizontal overflow")
        if dom["unlabeledControls"]:
            failures.append(f"{label}: unlabeled controls {dom['unlabeledControls']}")
        if dom["duplicateIds"]:
            failures.append(f"{label}: duplicate IDs {dom['duplicateIds']}")
        broken = [media for media in dom["media"] if not media["ready"]]
        if broken:
            failures.append(f"{label}: visible media not ready {broken}")
    for item in interactions:
        dom = item.get("dom")
        if dom and dom["bodyHorizontalOverflow"]:
            failures.append(f"{item['state']}@{item.get('viewport')}: horizontal overflow")
    max_switch = max(switch_times) if switch_times else 0
    performance = {
        "workspaceSwitchMs": {"samples": switch_times, "median": round(sorted(switch_times)[len(switch_times) // 2], 2), "max": max_switch},
        "final": final_dom["performance"], "finalDomNodes": final_dom["domNodes"],
    }
    if max_switch > 500:
        failures.append(f"workspace switch exceeded 500ms: {max_switch}ms")
    report = {
        "url": args.url, "largeProject": args.large_project, "label": args.label,
        "offlineValidation": offline, "captures": captures, "interactions": interactions,
        "accessibility": {"focus": focus, "smallTargetAudit": final_dom["smallTargets"]},
        "performance": performance, "errors": errors, "projectSwitch": {"largeShotNodes": large_count, "restoredShotNodes": restored_count},
        "failures": failures,
    }
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(captures)} workspace captures, {len(interactions)} interaction captures, and {report_path}")
    if failures:
        print("Detail QA failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("All Studio v2 detail QA gates passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
