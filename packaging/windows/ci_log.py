"""Surface Windows CI step output as GitHub annotations (diagnostics only)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

log = Path(sys.argv[1])
label = sys.argv[2] if len(sys.argv) > 2 else log.stem
lines = log.read_text(encoding="utf-8", errors="replace").splitlines() if log.is_file() else []


def ascii_line(text: str) -> str:
    return text[:900].encode("ascii", "replace").decode("ascii")


keys = ("ERROR", "Error", "error:", "Traceback", "Exception", "FAILED",
        "AssertionError", "FileNotFoundError", "ModuleNotFoundError",
        "RuntimeError", "WinError", "WARNING", "missing", "cannot")
interesting = [ln for ln in lines if any(k in ln for k in keys)]
tail = [ln for ln in lines[-35:] if ln.strip()]
emit = []
for ln in (interesting[:25] + tail):
    cleaned = "::error::" + ascii_line(ln) if ln.strip() else ""
    if cleaned and cleaned not in emit:
        emit.append(cleaned)
for ln in emit[-45:]:
    print(ln, flush=True)

summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
if summary_path:
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write(f"## Windows {label} log (tail)\n\n```\n")
        fh.write("\n".join(ascii_line(ln) for ln in lines[-80:]))
        fh.write("\n```\n")
