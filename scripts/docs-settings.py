#!/usr/bin/env python
"""Write docs/pages/settings.qmd from the table of settings (walls.settings)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from walls import settings  # noqa: E402

target = ROOT / "docs" / "pages" / "settings.qmd"
target.write_text(settings.page() + "\n")
print(f"wrote {target} ({len(settings.SETTINGS)} settings)")
