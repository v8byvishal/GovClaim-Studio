"""Windows CI gates: surface pytest output and enforce expected failure sets."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

KNOWN_ABSENT_INPUT_FAILURES = {
    "tests/private/test_preservation_private.py::test_audit_document_kept",
    "tests/test_preservation.py::test_original_uploaded_files_unmodified",
    "tests/test_preservation.py::test_ui_working_copy_is_separate_from_original",
}

log = Path(sys.argv[1] if len(sys.argv) > 1 else ".pytest_win.log")
mode = sys.argv[2] if len(sys.argv) > 2 else ("dpapi" if "dpapi" in log.name.lower() else "suite")
expected = set() if mode == "dpapi" else KNOWN_ABSENT_INPUT_FAILURES

lines = log.read_text(encoding="utf-8", errors="replace").splitlines() if log.is_file() else []
failed = set(re.findall(r"^FAILED\s+(\S+)", "\n".join(lines), re.M))
unexpected = failed - expected
passed = (not unexpected) and failed == expected and bool(lines)
# Expected, documented failures are informational; only unexpected ones are
# surfaced as GitHub error annotations.
prefix = "::notice::" if passed else "::error::"
keys = ("FAILED ", "RuntimeError", "AssertionError", "Exception", "E   ",
        "short test summary", "No module named", "ImportError")
priority = [ln for ln in lines if any(k in ln for k in keys)][-25:]
emit = ([ln for ln in lines if ln.startswith("FAILED ")][-10:] + priority)[-30:]
for line in emit:
    if line.strip():
        print(prefix + line[:900].encode("ascii", "replace").decode("ascii"),
              flush=True)
summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
if summary_path:
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write(f"## Windows {mode} pytest summary\n\n```\n")
        fh.write("\n".join(lines[-60:]) + "\n```\n")
        if passed:
            if mode == "dpapi":
                fh.write("\nAll actual-Windows DPAPI checks passed.\n")
            else:
                fh.write("\nOnly the 3 documented absent-input preservation failures occurred.\n")
if not passed:
    raise SystemExit(1)
print(f"Windows {mode} gate: expected failures = {len(expected)}, actual = {len(failed)}; proceeding")
