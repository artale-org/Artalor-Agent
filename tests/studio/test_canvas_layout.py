"""Focused checks for Canvas contact-sheet layout and Fit semantics."""
from __future__ import annotations

import base64
import subprocess
import textwrap
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]
LAYOUT_SOURCE = base64.b64encode(
    (REPO / "frontend/studio/features/canvas/layout.js").read_bytes()
).decode("ascii")
LAYOUT_MODULE = f"data:text/javascript;base64,{LAYOUT_SOURCE}"


def run_layout(body: str) -> None:
    source = textwrap.dedent(
        f"""
        import assert from 'node:assert/strict';
        import * as layout from {LAYOUT_MODULE!r};
        {body}
        """
    )
    result = subprocess.run(
        ["node", "--input-type=module", "-e", source],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_explicit_fit_contains_all_40_shots_at_release_viewports():
    run_layout(
        """
        const shots = Array.from({length: 40}, (_, index) => ({id: index + 1}));
        for (const [width, height] of [[600, 624], [856, 624], [1016, 756], [1208, 880]]) {
          const nodes = layout.defaultNodes(shots, {viewportWidth: width, viewportHeight: height});
          const transform = layout.fitTransform(nodes, width, height);
          assert.ok(transform.scale >= layout.MIN_ZOOM);
          for (const node of nodes) {
            const left = transform.x + node.x * transform.scale;
            const top = transform.y + node.y * transform.scale;
            const right = left + node.width * transform.scale;
            const bottom = top + node.height * transform.scale;
            assert.ok(left >= 23.9, `${width}: left ${left}`);
            assert.ok(top >= 23.9, `${width}: top ${top}`);
            assert.ok(right <= width - 23.9, `${width}: right ${right}`);
            assert.ok(bottom <= height - 23.9, `${width}: bottom ${bottom}`);
          }
        }
        """
    )


def test_initial_readable_fit_preserves_dense_card_legibility():
    run_layout(
        """
        const shots = Array.from({length: 40}, (_, index) => ({id: index + 1}));
        const nodes = layout.defaultNodes(shots, {viewportWidth: 600, viewportHeight: 624});
        const readable = layout.readableFitTransform(nodes, 600, 624);
        const overview = layout.fitTransform(nodes, 600, 624);
        assert.equal(readable.scale, 0.44);
        assert.ok(overview.scale < readable.scale);
        assert.ok(overview.scale >= layout.MIN_ZOOM);

        const six = layout.defaultNodes(shots.slice(0, 6), {viewportWidth: 1208, viewportHeight: 880});
        assert.deepEqual(layout.readableFitTransform(six, 1208, 880), layout.fitTransform(six, 1208, 880));
        """
    )
