"""Resource and mutable-data locations, for source and frozen distributions."""
from __future__ import annotations

import os
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
APP_ROOT = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", APP_ROOT)) if FROZEN else APP_ROOT
# Preserve source upgrades' existing portable directory layout. A Windows
# installed application must not write its data into Program Files or _MEIPASS.
APP_DATA = (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "SmartAgent") if FROZEN else APP_ROOT

if FROZEN:
    # Packaged build uses a bundled Playwright browser cache.
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "0")
