"""Phase 1 test: preservation of the distributable source inputs.

The distributable manifest intentionally contains NO patient bill PDFs and
no patient-specific report (see PHASE_2_1_CORRECTION_REPORT.md); the full
manifest covering the private sources lives in tests/private/.
"""
import hashlib
import json
from pathlib import Path

from app.models import DepartmentLineItem, PortalClaimPaste
from app.catalogue import CGHS_CATALOGUE_JSON

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "tests" / "input_manifest.sha256"

SAFE_ENTRIES = {
    "GovClaim_Studio_Dual_Scheme_UI_Starter.html",
    "New CGHS rates applicable to empanelled.pdf",
    "README.md",
}


def _manifest_entries() -> dict:
    entries = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, name = line.split("  ", 1)
        entries[name.strip()] = digest
    return entries


def test_distributable_manifest_has_no_patient_pdfs():
    """Regression: the shipped manifest must not reference patient bills."""
    entries = _manifest_entries()
    assert set(entries) == SAFE_ENTRIES
    for name in entries:
        assert not name[0].isdigit(), f"patient bill entry in manifest: {name}"
        assert "AUDIT" not in name.upper(), f"patient report in manifest: {name}"


def test_original_uploaded_files_unmodified():
    for name, digest in _manifest_entries().items():
        path = ROOT / name
        assert path.exists(), f"missing original input: {name}"
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        assert actual == digest, f"original input was modified: {name}"


def test_ui_working_copy_is_separate_from_original():
    """The starter stays untouched; fixes live only in app/static/index.html."""
    entries = _manifest_entries()
    original = (ROOT / "GovClaim_Studio_Dual_Scheme_UI_Starter.html").read_bytes()
    working = (ROOT / "app" / "static" / "index.html").read_bytes()
    assert hashlib.sha256(original).hexdigest() == entries[
        "GovClaim_Studio_Dual_Scheme_UI_Starter.html"]
    assert original != working  # Phase 1 fixes applied only to the copy


def test_catalogue_json_keeps_raw_source_values():
    payload = json.loads(CGHS_CATALOGUE_JSON.read_text(encoding="utf-8"))
    assert "base_rate_column" not in payload
    assert "ward_multiplier_applied" not in payload
    assert payload["rate_source"] == "direct_master_ward_rates"
    by_code = {r["code"]: r for r in payload["records"]}
    cn001 = by_code["CN001"]
    # raw workbook rate strings preserved verbatim, no computed/base fields
    assert cn001["rate_general_raw"] == "350.00"
    assert cn001["rate_semi_private_raw"] == "350.00"
    assert cn001["rate_private_raw"] == "350.00"
    assert cn001["description"] == "Consultation OPD"
    assert "Cghs_Rate GENERAL WARD.xlsx" in cn001["source_file"]
    assert cn001["source_rows"] == {"general": 3, "semi_private": 3,
                                    "private": 3}
    for key in ("base_rate", "rate_base", "ward_adjusted", "multiplier"):
        assert key not in cn001


def test_portal_raw_text_preserved_verbatim():
    raw = "SL Code Description Qty Rate Amount\r\n1 CN001 Consultation OPD 1 350 350\n\tweird   spacing"
    paste = PortalClaimPaste(scheme="cghs", raw_text=raw)
    data = paste.to_dict()
    assert data["raw_text"] == raw          # byte-for-byte, never rewritten
    assert data["parse_status"] == "not_parsed"


def test_line_item_keeps_raw_and_parsed_values():
    item = DepartmentLineItem(
        scheme="cghs", department="Cathlab Consumables", section="payer",
        qty_raw="0.25", qty=None,
        unit_rate_raw="2,437.50", unit_rate=None,
        amount_raw="609.38", amount=None,
        description_raw="TEST CATHETER LONG SHEATH 6FR 45CM REF-TEST (SYNTHETIC)",
        alias_code_raw="CGHS-C\nN002-20\n25",
        source_page=4,
    )
    data = item.to_dict()
    assert data["qty_raw"] == "0.25"
    assert data["unit_rate_raw"] == "2,437.50"
    assert data["amount_raw"] == "609.38"
    assert data["alias_code_raw"] == "CGHS-C\nN002-20\n25"
    assert data["source_page"] == 4
