# Studio v2 offline validation

Run the complete deterministic suite from the repository root:

```bash
python tests/studio/validate_studio.py
```

The command runs importer, Flask API, v1 regression, and Playwright browser tests. It removes provider API-key variables, copies synthetic ad/story/narrative fixtures into pytest temporary directories, serves Studio on an ephemeral localhost port, and shuts down Chromium and the test server in fixture cleanup. It never reads or writes the repository's real `task_data/`.

Requirements: Python packages `pytest`, `flask`, and `playwright`, plus an installed Playwright Chromium browser. The backend virtual environment does not include pytest in every checkout, so the command intentionally uses the invoking Python interpreter.

Fixture coverage includes complete ad assets, stale absolute paths and multiple versions, a story with no storyboard/video, and a narrative with null/missing versions. API coverage includes revisions, request idempotency, conflicts, traversal rejection, source immutability, atomic overlay failure, command replay, and reload persistence. The browser flow covers project selection, cross-workspace selection, Canvas movement, take selection, clip move/trim, deterministic local Copilot review/apply, Activity, reload persistence, and console/page/network error assertions.

## Live visual QA

Run the independent visual/DOM gate against the already-running Studio server (the script never restarts it):

```bash
python tests/studio/visual_qa.py --label final
```

The default target is the narrative Studio v2 URL on `[::1]:9008`. Override it with `--url` when needed. The run captures Board, Stage, and Compose at 1920×1080, 1440×900, 1280×800, and 1024×768. Screenshots and the machine-readable report are written to `/tmp/artalor-studio-v2-<label>-*`; screenshots are review artifacts and must not be committed.

The gate checks page/console/critical-request failures, populated module mounts, project switching, active workspace visibility, six-shot project state, take and clip controls, body overflow, top-level panel overlap, composer/shelf overlap, and a visible initial keyboard-focus indicator. Inspect every image with a VLM as well: DOM geometry cannot judge hierarchy, asset prominence, readability, panel balance, inspector usefulness, timeline finish, Copilot calmness, state clarity, responsive composition, accessibility, or visual consistency. Score those twelve categories from 0–10 and require a target of at least 8 in each, with no category below 7.

For iterative review, preserve separate `--label baseline` and `--label final` runs, send defects to the owning implementation agent with exact screenshot paths and measured overlap evidence, and recapture all twelve states after peer changes.

## Release detail QA

Run the independent final-pass harness against the stable live server:

```bash
python tests/studio/detail_qa.py \
  --label release-final \
  --output-dir /tmp/artalor-v2-detail-final \
  --report /tmp/artalor-v2-detail-final-report.json
```

This gate runs `validate_studio.py`, captures settled Board, Stage, and Compose states at all four release viewports, opens the project picker, captures selected/focused Board, Stage, and Compose interaction states, switches to a 40-shot production at 1920×1080 and 1024×768, restores the requested project, and records console, page, HTTP, media, accessibility, DOM, transfer, load, and workspace-switch metrics. Expected media `net::ERR_ABORTED` events caused by leaving a playing workspace are retained as evidence but are not treated as load failures; HTTP errors, broken visible media, unexpected request failures, unlabeled controls, duplicate IDs, overflow, missing focus indication, and switches over 500 ms fail the gate.

All screenshots and JSON reports are `/tmp` release artifacts and must not be committed. Final visual sign-off also requires reviewing the complete capture set with the twelve-category VLM rubric from the visual QA section, with every category at least 8.5 and no critical or major defect.
