"""Surface Windows CI step output as GitHub annotations (diagnostics only)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

log = Path(sys.argv[1])
label = sys.argv[2] if len(sys.argv) > 2 else log.stem
text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
lines = text.splitlines()
passed = "=== Build OK" in text or ("1 passed" in text and "FAILED" not in text)
prefix = "::notice::" if passed else "::error::"


def ascii_line(text: str, limit: int = 900) -> str:
    return text[:limit].encode("ascii", "replace").decode("ascii")


if label == "e2e":
    # Emit the pytest failure section compactly as one annotation so the
    # GitHub 50-annotation cap does not hide the actual diagnostic tail.
    start = next((i for i, ln in enumerate(lines)
                  if "FAILURES" in ln and ln.startswith("=")), 0)
    block = " | ".join(ln for ln in lines[start:] if ln.strip())
    if block:
        print(prefix + ascii_line(block, 12000), flush=True)
elif passed:
    print("::notice::Windows " + label + " step succeeded", flush=True)
else:
    keys = ("ERROR", "Error", "error:", "Traceback", "Exception", "FAILED",
            "AssertionError", "FileNotFoundError", "ModuleNotFoundError",
            "RuntimeError", "WinError", "WARNING", "missing", "cannot")
    interesting = [ln for ln in lines if any(k in ln for k in keys)]
    tail = [ln for ln in lines[-25:] if ln.strip()]
    emit = []
    for ln in (interesting[:20] + tail):
        cleaned = prefix + ascii_line(ln) if ln.strip() else ""
        if cleaned and cleaned not in emit:
            emit.append(cleaned)
    for ln in emit[-30:]:
        print(ln, flush=True)

summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
if summary_path:
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write(f"## Windows {label} log (tail)\n\n```\n")
        fh.write("\n".join(ascii_line(ln) for ln in lines[-120:]))
        fh.write("\n```\n")
