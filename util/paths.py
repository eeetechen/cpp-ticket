"""Where to find bundled resources in source and PyInstaller builds."""

from __future__ import annotations

import sys
from pathlib import Path


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def resource_path(*parts: str) -> Path:
    """Resolve a bundled asset path (works for source and frozen builds)."""

    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        return Path(frozen_root).joinpath(*parts)
    return project_root().joinpath(*parts)


__all__ = ["project_root", "resource_path"]
