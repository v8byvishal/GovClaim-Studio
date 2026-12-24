"""CGHS master rate replacement — workbook-to-catalogue and calculation tests.

Verifies the three authoritative Excel workbooks are imported completely
and verbatim, SHA-256 checksums are enforced, direct ward master rates
replace all multipliers, and non-numeric master cells are never coerced.
No patient data; synthetic fixtures only.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal

import pytest

from app.catalogue import (CGHS_CATALOGUE_JSON, CGHSRateCatalogue,
                           EXPECTED_CGHS_RECORDS, RATE_COLUMNS,
                           WARD_TO_COLUMN)
from app.pdfgen import prepare_analyses, validate_finalize
from app.rates import (WARD_RATE_COLUMNS, calculate_procedure_rate,
                       match_extraction)
from tools.import_cghs_catalogue import (
    MASTER_WORKBOOKS, OUT_JSON, import_catalogue, parse_rate, read_master_workbook,
)

WORKBOOK_SHA = {
    "general": "4b6541d6995f607f3ae217a509fac220f0b15ecbc99be4246c984fb5d91665a4",
    "semi_private": "e493be2a5e8c4669b939a436bb06ee1bc810cd0339849eb617848ff4980fee46",
    "private": "b95e0e48d0341f171759eaebcbff4d228ebfa27c692b6f8bf16aaccd5bbd3cfa",
}


@pytest.fixture(scope="module")
def catalogue():
    return CGHSRateCatalogue.load()


def test_workbook_checksums_exact():
    from pathlib import Path
    ROOT = Path(__file__).resolve().parents[1]
    for ward, (name, _label, expected) in MASTER_WORKBOOKS.items():
        assert expected == WORKBOOK_SHA[ward]
        path = ROOT / name
        assert path.is_file()
        assert hashlib.sha256(path.read_bytes()).hexdigest() == expected


def test_importer_reproduces_installed_catalogue(catalogue):
    """Re-importing the three workbooks reproduces every record verbatim."""
    rebuilt = import_catalogue()
    installed = json.loads(CGHS_CATALOGUE_JSON.read_text(encoding="utf-8"))
    for key in ("scheme", "source_type", "source_file", "source_files",
                "record_count", "rate_columns", "ward_column_map",
                "rate_source",
                "numeric_rate_counts", "review_required_rows",
                "ward_differing_rate_rows"):
        assert rebuilt[key] == installed[key], key
    assert "base_rate_column" not in rebuilt and "ward_multiplier_applied" not in rebuilt
    assert rebuilt["records"] == installed["records"]
    assert len(rebuilt["records"]) == EXPECTED_CGHS_RECORDS == 2594
    assert OUT_JSON == CGHS_CATALOGUE_JSON


def test_every_catalogue_record_matches_all_three_workbooks(catalogue):
    workbooks = {w: read_master_workbook(w) for w in MASTER_WORKBOOKS}
    assert all(len(d) == 2594 for d in workbooks.values())
    for rec in catalogue:
        assert rec.code in workbooks["general"]
        assert rec.sr == workbooks["general"][rec.code]["sr"]
        assert rec.description == workbooks["general"][rec.code]["description"]
        assert rec.speciality == workbooks["general"][rec.code]["speciality"]
        assert rec.tier == workbooks["general"][rec.code]["tier"]
        assert rec.facility == workbooks["general"][rec.code]["facility"]
        for ward, col in WARD_RATE_COLUMNS.items():
            wb_key = "semi_private" if ward == "semi" else ward
            src = workbooks[wb_key][rec.code]
            assert getattr(rec, f"{col}_raw") == src["rate_raw"]
            assert getattr(rec, f"{col}_status") == src["rate_status"]
            expected_num, _ = parse_rate(src["rate_raw"])
            assert getattr(rec, col) == expected_num
            assert rec.source_rows[wb_key] == src["source_row"]


def test_no_multiplier_constants_or_arithmetic():
    import app.rates as rates
    assert not hasattr(rates, "WARD_MULTIPLIERS")
    assert not hasattr(rates, "VALID_BASE_COLUMNS")
    assert not hasattr(rates, "BASE_RATE_COLUMN")
    assert set(WARD_RATE_COLUMNS) == {"general", "semi", "private"}
    assert WARD_RATE_COLUMNS == {
        "general": "rate_general", "semi": "rate_semi_private",
        "private": "rate_private"}


def test_direct_ward_master_rates_no_arithmetic(catalogue):
    """1,177 codes have different rates across wards; each ward uses its
    own exact raw master value with no multiplication."""
    differing = [r for r in catalogue
                 if r.rate_general_raw != r.rate_semi_private_raw
                 or r.rate_private_raw != r.rate_semi_private_raw]
    assert len(differing) == 1177
    for rec in differing[:40]:
        for ward in ("general", "semi", "private"):
            calc = calculate_procedure_rate(
                rec, ward=ward, category="Procedure", qty="1.00",
                billed_amount=rec.ward_raw(ward), approved_mapping=True)
            assert calc["status"] == "calculated"
            assert calc["master_rate_raw"] == rec.ward_raw(ward)
            assert "ward_multiplier" not in calc
            assert calc["master_rate"] == calc["ward_rate"]
            assert calc["calculated_amount"] == calc["ward_rate"]
            assert calc["difference"] == "0.00"


def test_non_numeric_raw_rate_status_classification():
    assert parse_rate("350.00") == ("350.00", "numeric")
    assert parse_rate("Unlisted.00") == (None, "unlisted")
    assert parse_rate("38740+GST.00") == (None, "gst_extra")
    assert parse_rate("Rs 23,625(Inclusive of GST).00") == (
        None, "gst_inclusive")
    assert parse_rate("23512.5.00") == (None, "malformed")


def test_non_numeric_cells_never_calculated(catalogue):
    review = [r for r in catalogue if r.rate_status != "numeric"]
    assert len(review) == 178
    for rec in review:
        for ward in ("general", "semi", "private"):
            out = calculate_procedure_rate(
                rec, ward=ward, category="Procedure", qty="2.00",
                billed_amount="1000.00", approved_mapping=True)
            if out["master_rate_status"] == "numeric":
                assert out["status"] == "calculated"
            else:
                assert out["status"] == "rate_review_required"
                assert out["ward_rate"] is None
                assert out["calculated_amount"] is None
                assert out["difference"] is None
                assert out["master_rate_raw"] == rec.ward_raw(ward)


def test_extraction_match_uses_direct_master_rate(catalogue):
    ext = {"departments": [{"name": "Non Invasive Procedure",
                            "section": "payer", "items": [{
                                "department": "Non Invasive Procedure",
                                "section": "payer", "sl_no": "1",
                                "service_code": "DP083",
                                "description_raw": "SYNTHETIC PROCEDURE",
                                "item_name": "SYNTHETIC PROCEDURE",
                                "qty": "2.00", "unit_rate": "36000.00",
                                "amount": "36000.00", "source_page": 3,
                            }]}]}
    mapping = [{"item_ref": {"dept_index": 0, "item_index": 0},
                "hospital_description": "SYNTHETIC PROCEDURE",
                "catalogue_code": "DP083", "status": "approved",
                "history": []}]
    for ward, expected_rate, expected_amount in (
        ("general", "17,100.00", "34,200.00"),
        ("semi", "18,000.00", "36,000.00"),
        ("private", "18,900.00", "37,800.00"),
    ):
        a = match_extraction(ext, catalogue, rate_mappings=mapping, ward=ward)
        assert a["production_enabled"] is True
        assert a["ward_rate_column"] == WARD_RATE_COLUMNS[ward]
        assert "ward_multiplier" not in a
        calc = a["items"][0]["calculation"]
        assert calc["status"] == "calculated"
        assert calc["ward_rate"] == expected_rate
        assert calc["calculated_amount"] == expected_amount
        assert calc["calculated_amount"] == expected_amount
        assert a["stats"]["ward_calculated"] == 1


def test_pdf_notice_reports_master_rates_active():
    claim = {"scheme": "cghs", "claim_id": "synthetic", "status": "draft"}
    validation = validate_finalize(claim, prepare_analyses(
        claim, CGHSRateCatalogue.load()))
    codes = {n["code"] for n in validation["notices"]}
    assert "master_rates_active" in codes
    assert "production_rates_disabled" not in codes
