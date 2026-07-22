# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Config package.

Historically ``backend/config`` was a *data* directory (JSON only). W4 (Direction
E, architecture) turns it into an importable package so that scattered magic
numbers can live in one documented place (:mod:`config.constants`) while the
JSON model/tool configs keep living next to it.

Import-safe: importing this package has no side effects.
"""

from __future__ import annotations
