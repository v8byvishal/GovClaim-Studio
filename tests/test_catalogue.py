"""Phase 1 test: CGHS catalogue import (count, columns, provenance)
and the no-base-column / no-multiplier rules."""
from decimal import Decimal

import pytest

from app.catalogue import (
    CGHS_CATALOGUE_JSON,
    CGHSRateCatalogue,
    EXPECTED_CGHS_RECORDS,
    RATE_COLUMNS,
    RailwayRateCatalogue,
    RateCatalogueError,
)


@pytest.fixture(scope="module")
def catalogue():
    return CGHSRateCatalogue.load()


def test_catalogue_file_exists_and_imported():
    assert CGHS_CATALOGUE_JSON.exists(), "run tools/import_cghs_catalogue.py first"
    import json
    payload = json.loads(CGHS_CATALOGUE_JSON.read_text(encoding="utf-8"))
    assert payload["scheme"] == "cghs"
    assert payload["record_count"] == EXPECTED_CGHS_RECORDS
    assert payload["base_rate_column"] is None
    assert payload["ward_multiplier_applied"] is False


def test_record_count_is_1998(catalogue):
    assert len(catalogue) == 1998


def test_codes_unique_and_sr_continuous(catalogue):
    codes = [r.code for r in catalogue]
    assert len(set(codes)) == 1998
    assert [r.sr for r in catalogue] == list(range(1, 1999))


def test_all_three_rate_columns_kept(catalogue):
    for col in RATE_COLUMNS:
        assert hasattr(catalogue._records[0], f"{col}_raw")
        assert hasattr(catalogue._records[0], col)  # Decimal property
    # spot-check known audit values: CN001 = 350 across all three columns
    cn001 = catalogue.get("CN001")
    assert cn001.rate_non_nabh_raw == "350"
    assert cn001.rate_nabh_raw == "350"
    assert cn001.rate_super_speciality_raw == "350"
    assert cn001.rate_non_nabh == Decimal("350.00")
    # a row where the columns differ (audit: Non-NABH < NABH in 1978 rows)
    lb001 = catalogue.get("LB001")
    assert lb001.rate_non_nabh_raw == "77" and lb001.rate_nabh_raw == "90"


def test_no_base_column_no_multiplier(catalogue):
    """Phase 1 rule: base column pending user confirmation; no ward maths."""
    assert catalogue.base_rate_column is None
    assert catalogue.status["base_rate_column"] is None
    assert catalogue.status["ward_multiplier_applied"] is False
    assert not any(
        "multiplier" in k or "base_rate" == k
        for k in vars(catalogue._records[0])
        if k != "base_rate_column"
    )


def test_provenance_present_on_every_record(catalogue):
    for r in catalogue:
        assert r.source_file == "New CGHS rates applicable to empanelled.pdf"
        assert isinstance(r.source_page, int) and 4 <= r.source_page <= 103
        assert r.speciality


def test_rate_strings_are_source_verbatim(catalogue):
    """Raw printed strings preserved; parsed Decimal never rewrites raw."""
    for r in list(catalogue)[:50]:
        assert r.rate_nabh_raw == r.rate_nabh_raw.strip()
        assert "," not in r.rate_nabh_raw  # catalogue prints plain integers
        assert Decimal(r.rate_nabh_raw) == r.rate_nabh


def test_railway_store_stays_pending():
    store = RailwayRateCatalogue()
    assert len(store) == 0
    status = store.status
    assert status["status"] == "pending_catalogue"
    assert status["count"] == 0
    assert status["base_rate_column"] is None
    assert "not supplied yet" in status["note"]


def test_malformed_catalogue_rejected():
    with pytest.raises(RateCatalogueError):
        CGHSRateCatalogue([], source_file="whatever.pdf")  # wrong count must fail validation
