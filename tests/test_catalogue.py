"""CGHS master catalogue import: 2,594 codes from three ward XLSX workbooks,
direct ward master rates, verbatim raw strings, and no multipliers."""
import hashlib
import json
from decimal import Decimal

import pytest

from app.catalogue import (
    CGHS_CATALOGUE_JSON,
    CGHSRateCatalogue,
    EXPECTED_CGHS_RECORDS,
    RATE_COLUMNS,
    RailwayRateCatalogue,
    RateCatalogueError,
    WARD_TO_COLUMN,
)

EXPECTED_SHA = {
    "Cghs_Rate GENERAL WARD.xlsx":
        "4b6541d6995f607f3ae217a509fac220f0b15ecbc99be4246c984fb5d91665a4",
    "CGHS SEMI PRIVATE WARD.xlsx":
        "e493be2a5e8c4669b939a436bb06ee1bc810cd0339849eb617848ff4980fee46",
    "CGHS PRIVATE WARD.xlsx":
        "b95e0e48d0341f171759eaebcbff4d228ebfa27c692b6f8bf16aaccd5bbd3cfa",
}


@pytest.fixture(scope="module")
def catalogue():
    return CGHSRateCatalogue.load()


def test_catalogue_file_exists_and_imported():
    assert CGHS_CATALOGUE_JSON.exists(), "run python tools/import_cghs_catalogue.py"
    payload = json.loads(CGHS_CATALOGUE_JSON.read_text(encoding="utf-8"))
    assert payload["scheme"] == "cghs"
    assert payload["source_type"] == "xlsx_master_ward_rate_lists"
    assert payload["rate_source"] == "direct_master_ward_rates"
    assert payload["record_count"] == EXPECTED_CGHS_RECORDS == 2594
    assert payload["rate_columns"] == list(RATE_COLUMNS)
    assert "base_rate_column" not in payload
    assert "ward_multiplier_applied" not in payload
    assert payload["ward_differing_rate_rows"] == 1177
    assert payload["review_required_rows"] == 178
    assert payload["numeric_rate_counts"] == {
        "rate_general": 2416, "rate_semi_private": 2417, "rate_private": 2416}
    for w, info in payload["source_files"].items():
        assert info["sha256"] == EXPECTED_SHA[info["file"]]
        assert info["record_count"] == 2594


def test_record_count_is_2594(catalogue):
    assert len(catalogue) == 2594


def test_codes_unique_and_sr_continuous(catalogue):
    codes = [r.code for r in catalogue]
    assert len(set(codes)) == 2594
    assert [r.sr for r in catalogue] == list(range(1, 2595))


def test_all_three_ward_master_columns_kept(catalogue):
    assert RATE_COLUMNS == ("rate_general", "rate_semi_private", "rate_private")
    assert WARD_TO_COLUMN["semi"] == "rate_semi_private"
    for col in RATE_COLUMNS:
        assert hasattr(catalogue._records[0], f"{col}_raw")
        assert hasattr(catalogue._records[0], f"{col}_status")
        assert hasattr(catalogue._records[0], col)
    # CN001 = ₹350.00 across all three ward workbooks
    cn001 = catalogue.get("CN001")
    for col in RATE_COLUMNS:
        assert getattr(cn001, f"{col}_raw") == "350.00"
        assert getattr(cn001, col) == "350.00"
        assert cn001.ward_rate(col.replace("rate_", "")) == Decimal("350.00")
    # DP083: ward-specific master rates, no multiplier involved
    dp083 = catalogue.get("DP083")
    assert dp083.rate_general_raw == "17100.00"
    assert dp083.rate_semi_private_raw == "18000.00"
    assert dp083.rate_private_raw == "18900.00"
    assert dp083.ward_rate("general") == Decimal("17100.00")
    assert dp083.ward_rate("semi") == Decimal("18000.00")
    assert dp083.ward_rate("private") == Decimal("18900.00")


def test_no_base_column_no_multiplier(catalogue):
    """Direct ward master rates: no base column and no multiplier fields."""
    assert not hasattr(catalogue, "base_rate_column")
    assert "base_rate_column" not in catalogue.status
    assert "ward_multiplier_applied" not in catalogue.status
    assert catalogue.status["rate_source"] == "direct_master_ward_rates"
    assert not any("multiplier" in k or "base_rate" == k
                   for k in vars(catalogue._records[0]))


def test_non_numeric_master_cells_never_coerced(catalogue):
    unlisted = catalogue.get("US003")
    assert unlisted.rate_general_raw == "Unlisted.00"
    assert unlisted.rate_general is None
    assert unlisted.rate_general_status == "unlisted"
    assert unlisted.ward_rate("general") is None
    typo = catalogue.get("OG014")
    assert typo.rate_general_raw == "23512.5.00"
    assert typo.rate_general_status == "malformed"
    assert typo.rate_general is None
    assert typo.rate_semi_private == "24750.00"
    statuses = [getattr(r, f"{col}_status")
                for r in catalogue for col in RATE_COLUMNS]
    assert "unlisted" in statuses and "gst_extra" in statuses
    assert "gst_inclusive" in statuses and "malformed" in statuses
    for r in catalogue:
        for col in RATE_COLUMNS:
            status = getattr(r, f"{col}_status")
            value = getattr(r, col)
            if status == "numeric":
                assert Decimal(value) == Decimal(getattr(r, f"{col}_raw"))
            else:
                assert value is None


def test_provenance_present_on_every_record(catalogue):
    for r in catalogue:
        assert all(name in r.source_file for name in EXPECTED_SHA)
        assert isinstance(r.source_rows, dict)
        assert set(r.source_rows) == {"general", "semi_private", "private"}
        assert all(3 <= row <= 2596 for row in r.source_rows.values())
        assert r.source_row == r.source_rows["general"]
        assert r.tier == "TIER II" and r.facility == "NABH"
        assert r.speciality


def test_rate_strings_are_source_verbatim(catalogue):
    """Raw workbook strings preserved verbatim (including '.00' suffix)."""
    for r in catalogue:
        for col in RATE_COLUMNS:
            raw = getattr(r, f"{col}_raw")
            assert raw == raw.strip()
    assert catalogue.get("CN001").rate_general_raw == "350.00"


def test_railway_store_stays_pending():
    store = RailwayRateCatalogue()
    assert len(store) == 0
    status = store.status
    assert status["status"] == "pending_catalogue"
    assert status["count"] == 0
    assert "base_rate_column" not in status
    assert "not supplied yet" in status["note"]


def test_malformed_catalogue_rejected():
    with pytest.raises(RateCatalogueError):
        CGHSRateCatalogue([], source_file="whatever.xlsx")
