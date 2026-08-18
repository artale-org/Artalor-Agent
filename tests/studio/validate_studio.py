#!/usr/bin/env python3
"""Run all Studio v2 offline validation from a clean temporary environment."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TESTS = [
    REPO / "backend/tests/test_studio_importer.py",
    REPO / "backend/tests/test_studio_api.py",
    REPO / "backend/tests/test_studio_v1_regression.py",
    REPO / "tests/studio/test_studio_browser.py",
]


def main() -> int:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO / "backend") + os.pathsep + env.get("PYTHONPATH", "")
    # Provider variables are deliberately removed. The suite must remain offline.
    for key in list(env):
        if key.endswith("_API_KEY") or key in {"OPENAI_API_KEY", "REPLICATE_API_TOKEN", "FAL_KEY"}:
            env.pop(key, None)
    command = [sys.executable, "-m", "pytest", "-q", *map(str, TESTS)]
    print("Studio v2 offline validation:", " ".join(command), flush=True)
    return subprocess.call(command, cwd=REPO, env=env)


if __name__ == "__main__":
    raise SystemExit(main())
