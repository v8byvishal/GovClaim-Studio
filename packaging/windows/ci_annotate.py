"""Surface Windows CI failure output as GitHub Actions annotations + summary."""
from __future__ import annotations

import os
from pathlib import Path

log = Path(".pytest_win.log")
lines = log.read_text(encoding="utf-8", errors="replace").splitlines() if log.is_file() else ["(no pytest log)"]
tail = lines[-60:]
for line in tail:
    if line.strip():
        print("::error::" + line[:900], flush=True)
summary = os.environ.get("GITHUB_STEP_SUMMARY")
if summary:
    with open(summary, "a", encoding="utf-8") as fh:
        fh.write("## Windows test failure tail\n\n```\n")
        fh.write("\n".join(tail) + "\n```\n")
