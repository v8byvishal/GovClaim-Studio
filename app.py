"""GovClaim Studio — secure local launcher (Phase 3.5).

``python app.py`` now runs the exact same secured application as
``python -m app.server`` and ``packaging/windows/entry.py``: Owner/Admin
authentication, CSRF protection, encrypted claim/settings storage and
loopback-only binding.

The original unauthenticated plaintext SQLite server (2,801 bytes, SHA-256
550d20f3e533b2c67272ac95341974009b0a6e54b6143b4d035a814ecce527d4) is
preserved byte-for-byte as member ``original_legacy_app.py`` inside the
non-executable historical archive ``reference/original_legacy_app.zip``. It
must never be extracted and executed.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.server import main

if __name__ == "__main__":
    sys.exit(main())
