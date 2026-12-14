"""Private-source preservation tests: the full manifest covering the original
patient bill PDFs and the Phase 0 audit document (workspace only — the full
manifest and the audit file are never distributed).
"""
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
MANIFEST = ROOT / "tests" / "private" / "input_manifest_full.sha256"


def _manifest_entries() -> dict:
    entries = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, name = line.split("  ", 1)
        entries[name.strip()] = digest
    return entries


def test_full_manifest_covers_all_audited_inputs():
    entries = _manifest_entries()
    expected = {
        "GovClaim_Studio_Dual_Scheme_UI_Starter.html",
        "PROJECT_INPUT_AUDIT.md",
        "35394.pdf", "39538(1).pdf", "43252.pdf", "43514.pdf", "44061.pdf",
        "New CGHS rates applicable to empanelled.pdf",
        "README.md",
    }
    assert expected <= set(entries)


def test_private_source_pdfs_unmodified():
    for name, digest in _manifest_entries().items():
        path = ROOT / name
        if not path.exists():
            import pytest
            pytest.skip(f"private source unavailable: {name}")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        assert actual == digest, f"original input was modified: {name}"


def test_audit_document_kept():
    entries = _manifest_entries()
    audit = ROOT / "PROJECT_INPUT_AUDIT.md"
    if not audit.exists():
        # workspace-only file (gitignored, never distributed) — absent on
        # CI and in any public checkout, same policy as the bill PDFs
        import pytest
        pytest.skip("workspace-only audit document unavailable")
    assert hashlib.sha256(audit.read_bytes()).hexdigest() == entries[
        "PROJECT_INPUT_AUDIT.md"]
    text = audit.read_text(encoding="utf-8")
    assert "Phase 0 complete" in text
