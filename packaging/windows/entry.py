"""PyInstaller entry point for the GovClaim Studio Windows portable build.

Kept trivial on purpose: all behaviour lives in ``app.server.main`` so the
EXE and ``python -m app.server`` run the exact same code path.
"""
from __future__ import annotations

import sys

from app.server import main

if __name__ == "__main__":
    sys.exit(main())
