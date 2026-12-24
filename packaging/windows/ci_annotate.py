"""Surface Windows CI failure output as GitHub Actions annotations + summary."""
from __future__ import annotations

import os
from pathlib import Path

log = Path(".pytest_win.log")
lines = log.read_text(encoding="utf-8", errors="replace").splitlines() if log.is_file() else ["(no pytest log)"]
tail = lines[-60:]
keys = ("FAILED ", "RuntimeError", "AssertionError", "Exception", "E   ",
        "short test summary", "No module named", "ImportError")
failed = [ln for ln in lines if ln.startswith("FAILED ")][-10:]
priority = [ln for ln in lines if any(k in ln for k in keys)][-25:]
emit = (failed + priority if priority else tail)[-30:]
for line in emit:
    if line.strip():
        safe = line[:900].encode("ascii", "replace").decode("ascii")
        print("::error::" + safe, flush=True)
summary = os.environ.get("GITHUB_STEP_SUMMARY")
if summary:
    with open(summary, "a", encoding="utf-8") as fh:
        fh.write("## Windows test failure tail\n\n```\n")
        fh.write("\n".join(tail) + "\n```\n")
