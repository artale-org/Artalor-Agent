# Studio v2 offline validation

Run the complete deterministic suite from the repository root:

```bash
python tests/studio/validate_studio.py
```

The command runs importer, Flask API, v1 regression, and Playwright browser tests. It removes provider API-key variables, copies synthetic ad/story/narrative fixtures into pytest temporary directories, serves Studio on an ephemeral localhost port, and shuts down Chromium and the test server in fixture cleanup. It never reads or writes the repository's real `task_data/`.

Requirements: Python packages `pytest`, `flask`, and `playwright`, plus an installed Playwright Chromium browser. The backend virtual environment does not include pytest in every checkout, so the command intentionally uses the invoking Python interpreter.

Fixture coverage includes complete ad assets, stale absolute paths and multiple versions, a story with no storyboard/video, and a narrative with null/missing versions. API coverage includes revisions, request idempotency, conflicts, traversal rejection, source immutability, atomic overlay failure, command replay, and reload persistence. The browser flow covers project selection, cross-workspace selection, Canvas movement, take selection, clip move/trim, deterministic local Copilot review/apply, Activity, reload persistence, and console/page/network error assertions.
