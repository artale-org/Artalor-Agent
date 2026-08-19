#!/usr/bin/env python3
"""Capture Studio workspaces and enforce deterministic visual/DOM QA gates.

This script targets the already-running Studio server. It never starts, stops, or
mutates the server and writes screenshots/reports only beneath /tmp by default.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

DEFAULT_URL = "http://[::1]:9008/studio.html?task_id=narrative_video_langgraph_20260723231312"
VIEWPORTS = ((1920, 1080), (1440, 900), (1280, 800), (1024, 768))
WORKSPACES = ("board", "stage", "compose")
LAYOUT_SELECTORS = {
    "context": ".context-bar",
    "navigator": "#production-navigator",
    "workspace": ".workspace",
    "inspector": ".inspector",
    "copilot": ".copilot-rail",
    "dock": ".production-dock",
}
MOUNT_SELECTORS = (
    "#studio-project-select",
    "#studio-outline",
    "#workspace-board",
    "#workspace-stage",
    "#workspace-compose",
    "#studio-inspector",
    "#studio-copilot",
    "#studio-jobs",
    "#studio-activity",
    "#composer-mount",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--label", default="live", help="Filename label, for example baseline or final")
    parser.add_argument("--output-dir", type=Path, default=Path("/tmp"))
    parser.add_argument("--report", type=Path, help="JSON report path (defaults under output-dir)")
    parser.add_argument("--headed", action="store_true")
    return parser.parse_args()


def intersection(a: dict[str, float], b: dict[str, float]) -> tuple[float, float]:
    return (
        max(0.0, min(a["right"], b["right"]) - max(a["left"], b["left"])),
        max(0.0, min(a["bottom"], b["bottom"]) - max(a["top"], b["top"])),
    )


def visible_boxes(page, selectors: dict[str, str]) -> dict[str, dict[str, float]]:
    return page.evaluate(
        """selectors => Object.fromEntries(Object.entries(selectors).flatMap(([name, selector]) => {
          const node = document.querySelector(selector);
          if (!node) return [];
          const style = getComputedStyle(node);
          const rect = node.getBoundingClientRect();
          const visible = style.display !== 'none' && style.visibility !== 'hidden' &&
            Number(style.opacity) > 0 && rect.width > 1 && rect.height > 1 &&
            rect.right > 0 && rect.bottom > 0 && rect.left < innerWidth && rect.top < innerHeight;
          return visible ? [[name, {left: rect.left, top: rect.top, right: rect.right,
            bottom: rect.bottom, width: rect.width, height: rect.height}]] : [];
        }))""",
        selectors,
    )


def layout_overlaps(boxes: dict[str, dict[str, float]]) -> list[dict[str, Any]]:
    overlaps = []
    names = list(boxes)
    for index, first in enumerate(names):
        for second in names[index + 1 :]:
            width, height = intersection(boxes[first], boxes[second])
            # Borders and sub-pixel rounding may meet by up to two pixels.
            if width > 2 and height > 2:
                overlaps.append({"panels": [first, second], "width": round(width, 2), "height": round(height, 2)})
    return overlaps


def collect_dom_metrics(page, workspace: str) -> dict[str, Any]:
    boxes = visible_boxes(page, LAYOUT_SELECTORS)
    metrics = page.evaluate(
        """({mounts, workspace}) => {
          const visible = node => {
            if (!node) return false;
            const s = getComputedStyle(node), r = node.getBoundingClientRect();
            return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 1 && r.height > 1;
          };
          const bodyText = document.body.innerText.replace(/\s+/g, ' ').trim();
          const parseColor = value => {
            const match = value.match(/rgba?\((\d+(?:\.\d+)?)[, ]+(\d+(?:\.\d+)?)[, ]+(\d+(?:\.\d+)?)(?:[, /]+(\d+(?:\.\d+)?))?\)/);
            return match ? [Number(match[1]), Number(match[2]), Number(match[3]), match[4] === undefined ? 1 : Number(match[4])] : null;
          };
          const luminance = rgb => {
            const channels = rgb.slice(0, 3).map(value => { const c = value / 255; return c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4; });
            return .2126 * channels[0] + .7152 * channels[1] + .0722 * channels[2];
          };
          const contrast = (a, b) => { const values = [luminance(a), luminance(b)].sort((x, y) => y - x); return (values[0] + .05) / (values[1] + .05); };
          const background = node => {
            for (let current = node; current; current = current.parentElement) {
              const color = parseColor(getComputedStyle(current).backgroundColor);
              if (color && color[3] > .95) return color;
            }
            return [9, 10, 12, 1];
          };
          const contrastViolations = [...document.querySelectorAll('button, a, input, textarea, select, label')]
            .filter(node => visible(node) && !node.disabled && (node.innerText || node.value || node.placeholder || node.getAttribute('aria-label') || '').trim())
            .flatMap(node => {
              const style = getComputedStyle(node), foreground = parseColor(style.color), bg = background(node);
              if (!foreground) return [];
              const ratio = contrast(foreground, bg), large = parseFloat(style.fontSize) >= 24 || (parseFloat(style.fontSize) >= 18.66 && Number(style.fontWeight) >= 700);
              const threshold = large ? 3 : 4.5;
              return ratio + .05 < threshold ? [{element: node.tagName.toLowerCase(), text: (node.innerText || node.value || node.placeholder || node.getAttribute('aria-label') || '').trim().slice(0, 80), ratio: Number(ratio.toFixed(2)), threshold}] : [];
            }).slice(0, 20);
          const composer = document.querySelector('.action-composer');
          const shelf = document.querySelector('.job-shelf');
          const rect = node => {
            if (!visible(node)) return null;
            const r = node.getBoundingClientRect();
            return {left:r.left, top:r.top, right:r.right, bottom:r.bottom, width:r.width, height:r.height};
          };
          const activePanel = document.querySelector('[role="tabpanel"]:not([hidden])');
          return {
            viewport: {width: innerWidth, height: innerHeight},
            body: {clientWidth: document.documentElement.clientWidth,
              scrollWidth: document.documentElement.scrollWidth,
              horizontalOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1},
            mounts: Object.fromEntries(mounts.map(selector => {
              const node = document.querySelector(selector);
              return [selector, {exists: !!node, childCount: node?.childElementCount || 0}];
            })),
            activePanel: activePanel?.id || null,
            activeWorkspaceVisible: visible(document.querySelector(`#workspace-${workspace}`)),
            projectOptions: document.querySelectorAll('#studio-project-select select option').length,
            boardShots: document.querySelectorAll('#workspace-board [data-entity-kind="shot"], #workspace-board [data-node-id]').length,
            stageTakes: document.querySelectorAll('#workspace-stage [data-take-id]').length,
            composeClips: document.querySelectorAll('#workspace-compose [data-clip-id]').length,
            hasShotProgress: /(?:6\s*\/\s*40|6\s+shots?)/i.test(bodyText),
            takeControls: !!document.querySelector('[aria-label="Previous take"]') && !!document.querySelector('[aria-label="Next take"]'),
            clipControls: document.querySelectorAll('#workspace-compose .compose-clip__handle--left, #workspace-compose .compose-clip__handle--right').length,
            contrastViolations,
            composer: rect(composer), shelf: rect(shelf),
            errorSurfaceVisible: visible(document.querySelector('#studio-error')),
            loadingVisible: visible(document.querySelector('#studio-loading')),
          };
        }""",
        {"mounts": MOUNT_SELECTORS, "workspace": workspace},
    )
    metrics["panels"] = boxes
    metrics["overlaps"] = layout_overlaps(boxes)
    composer, shelf = metrics.pop("composer"), metrics.pop("shelf")
    metrics["composerShelfOverlap"] = False
    if composer and shelf:
        width, height = intersection(composer, shelf)
        metrics["composerShelfOverlap"] = width > 2 and height > 2
    return metrics


def check_focus(page) -> dict[str, Any]:
    page.locator("body").click(position={"x": 1, "y": 1})
    page.keyboard.press("Tab")
    return page.evaluate(
        """() => {
          const node = document.activeElement;
          const s = node ? getComputedStyle(node) : null;
          return {tag: node?.tagName || null, label: node?.getAttribute('aria-label') || node?.textContent?.trim() || null,
            visibleIndicator: !!s && (s.outlineStyle !== 'none' || s.boxShadow !== 'none')};
        }"""
    )


def failures_for(captures: list[dict[str, Any]], errors: dict[str, list[str]], focus: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    if errors["page"]:
        failures.append(f"page errors: {errors['page']}")
    if errors["console"]:
        failures.append(f"console errors: {errors['console']}")
    if errors["requests"]:
        failures.append(f"failed critical requests: {errors['requests']}")
    if not focus.get("visibleIndicator"):
        failures.append(f"first keyboard target lacks visible focus indicator: {focus}")
    for capture in captures:
        label = f"{capture['workspace']}@{capture['viewport']}"
        dom = capture["dom"]
        if dom["body"]["horizontalOverflow"]:
            failures.append(f"{label}: body horizontal overflow")
        if dom["overlaps"]:
            failures.append(f"{label}: overlapping top-level panels {dom['overlaps']}")
        if dom["composerShelfOverlap"]:
            failures.append(f"{label}: composer overlaps job shelf")
        if not dom["activeWorkspaceVisible"]:
            failures.append(f"{label}: active workspace is not visible")
        if dom["errorSurfaceVisible"] or dom["loadingVisible"]:
            failures.append(f"{label}: loading/error overlay remains visible")
        if dom["contrastViolations"]:
            failures.append(f"{label}: interactive text contrast violations {dom['contrastViolations']}")
        missing = [name for name, value in dom["mounts"].items() if not value["exists"]]
        if missing:
            failures.append(f"{label}: missing mounts {missing}")
        active_mount = dom["mounts"][f"#workspace-{capture['workspace']}"]
        if active_mount["childCount"] == 0:
            failures.append(f"{label}: active workspace mount is empty")
        if capture["workspace"] == "board" and (dom["boardShots"] < 1 or not dom["hasShotProgress"]):
            failures.append(f"{label}: shot cards or 6-shot project state missing")
        if capture["workspace"] == "stage" and (dom["stageTakes"] < 1 or not dom["takeControls"]):
            failures.append(f"{label}: take cards or previous/next controls missing")
        if capture["workspace"] == "compose" and (dom["composeClips"] < 1 or dom["clipControls"] < 2):
            failures.append(f"{label}: clips or trim controls missing")
    return failures


def main() -> int:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report_path = args.report or args.output_dir / f"artalor-studio-v2-{args.label}-report.json"
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        print(f"Playwright is required: {error}", file=sys.stderr)
        return 2

    errors: dict[str, list[str]] = {"console": [], "page": [], "requests": []}
    captures: list[dict[str, Any]] = []
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=not args.headed)
        context = browser.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
        page = context.new_page()
        page.on("console", lambda message: errors["console"].append(message.text) if message.type == "error" and "favicon.ico" not in message.text else None)
        page.on("pageerror", lambda error: errors["page"].append(str(error)))
        page.on(
            "requestfailed",
            lambda request: errors["requests"].append(f"{request.resource_type} {request.method} {request.url}: {request.failure}")
            if request.resource_type in {"document", "stylesheet", "script", "xhr", "fetch", "image", "media"}
            and not (request.resource_type in {"image", "media"} and request.failure == "net::ERR_ABORTED")
            and "favicon.ico" not in request.url
            else None,
        )
        page.goto(args.url, wait_until="networkidle", timeout=30_000)
        page.locator("#studio-loading").wait_for(state="hidden", timeout=20_000)
        page.locator("#workspace-board").wait_for(state="visible")
        page.wait_for_timeout(700)

        # Verify that the project picker can switch, then restore the requested project.
        requested = re.search(r"[?&]task_id=([^&]+)", args.url)
        requested_value = requested.group(1) if requested else ""
        project_select = page.locator("#studio-project-select select")
        project_options = page.locator("#studio-project-select [data-project-id]")
        if project_select.count() and project_select.locator("option").count() > 1:
            original = project_select.input_value() or requested_value
            option_values = project_select.locator("option").evaluate_all("nodes => nodes.map(n => n.value)")
            alternatives = [value for value in option_values if value and value != original]
            if alternatives and original in option_values:
                project_select.select_option(alternatives[0])
                page.locator("#studio-loading").wait_for(state="hidden", timeout=20_000)
                page.wait_for_timeout(500)
                project_select.select_option(original)
                page.locator("#studio-loading").wait_for(state="hidden", timeout=20_000)
                page.wait_for_timeout(700)
        elif page.locator("#studio-project-select .studio-project-trigger").count():
            trigger = page.locator("#studio-project-select .studio-project-trigger")
            trigger.click()
            project_options.first.wait_for(state="visible")
            option_ids = project_options.evaluate_all("nodes => nodes.map(node => node.dataset.projectId)")
            alternatives = [value for value in option_ids if value and value != requested_value]
            if alternatives and requested_value in option_ids:
                page.locator(f"#studio-project-select [data-project-id='{alternatives[0]}']").evaluate("node => node.click()")
                page.locator("#studio-loading").wait_for(state="hidden", timeout=20_000)
                page.wait_for_timeout(500)
                trigger.click()
                page.locator(f"#studio-project-select [data-project-id='{requested_value}']").evaluate("node => node.click()")
                page.locator("#studio-loading").wait_for(state="hidden", timeout=20_000)
                page.wait_for_timeout(700)

        # Project loading intentionally raises transient success toasts. They are
        # not part of the steady-state workspace under review.
        page.locator("#studio-toast").wait_for(state="hidden", timeout=10_000)
        focus = check_focus(page)
        for width, height in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": height})
            page.wait_for_timeout(250)
            for workspace in WORKSPACES:
                page.locator(f"button[data-workspace='{workspace}']").click()
                page.locator(f"#workspace-{workspace}").wait_for(state="visible")
                page.wait_for_timeout(350)
                screenshot = args.output_dir / f"artalor-studio-v2-{args.label}-{workspace}-{width}x{height}.png"
                page.screenshot(path=str(screenshot), full_page=False)
                captures.append({
                    "workspace": workspace,
                    "viewport": f"{width}x{height}",
                    "screenshot": str(screenshot),
                    "dom": collect_dom_metrics(page, workspace),
                })
        context.close()
        browser.close()

    # De-duplicate repeated browser errors across captures/navigation.
    errors = {kind: list(dict.fromkeys(values)) for kind, values in errors.items()}
    failures = failures_for(captures, errors, focus)
    report = {"url": args.url, "label": args.label, "captures": captures, "errors": errors, "focus": focus, "failures": failures}
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(captures)} screenshots and report: {report_path}")
    if failures:
        print("Visual QA gates failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("All visual QA gates passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
