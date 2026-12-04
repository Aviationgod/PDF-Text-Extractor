"""Read ``.env`` from the project root into the process environment."""

from __future__ import annotations

import os
from pathlib import Path

from src.config import PROJECT_ROOT


def load_env(path: str | Path | None = None) -> None:
    """Set variables from ``.env``; ones already in the environment win."""
    target = Path(path) if path else PROJECT_ROOT / ".env"
    try:
        text = target.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        value = value.strip().strip("\"'")
        if value:
            os.environ.setdefault(name.strip(), value)
