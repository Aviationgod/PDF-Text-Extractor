"""Start the local upload UI.

    .venv/Scripts/python.exe run_web.py
    .venv/Scripts/python.exe run_web.py --port 8080 --open

Then open http://127.0.0.1:8000, drop in your PDFs and type the keywords.
The page needs no build step and no extra packages: the server uses only the
Python standard library.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from webapp.server import main

if __name__ == "__main__":
    raise SystemExit(main())
