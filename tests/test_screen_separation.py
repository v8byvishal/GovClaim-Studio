"""Phase 1 test: CGHS / Railway screen and data-model separation."""
import re
from pathlib import Path

from app.catalogue import CGHSRateCatalogue, RailwayRateCatalogue, RateCatalogueError
from app.models import CGHSClaim, RailwayClaim, new_claim

HTML = Path(__file__).resolve().parent.parent / "app" / "static" / "index.html"


def test_scheme_sections_are_distinct():
    html = HTML.read_text(encoding="utf-8")
    cghs = re.search(r'<section class="[^"]*" id="page-cghs".*?</section>', html, re.S)
    railway = re.search(r'<section class="[^"]*" id="page-railway".*?</section>', html, re.S)
    assert cghs and railway
    assert 'id="page-cghs"' in cghs.group(0)
    assert "rwPatientName" not in cghs.group(0)      # rw* ids only on railway
    assert 'id="patientName"' in cghs.group(0)
    assert "rwPatientName" in railway.group(0)
    assert 'id="patientName"' not in railway.group(0).replace("rwPatientName", "")


def test_scheme_scoped_controls_exist():
    html = HTML.read_text(encoding="utf-8")
    for plain, rw in [
        ("patientName", "rwPatientName"),
        # Phase 9.5 Section D: Railway has NO portal paste control —
        # CGHS keeps portalPaste, the Railway screen never gets one
        ("hospitalPdf", "rwHospitalPdf"),
        ("rateFile", "rwRateFile"),
        ("deptRows", "rwDeptRows"),
        ("generateClaim", "rwGenerateClaim"),
    ]:
        assert f'id="{plain}"' in html and f'id="{rw}"' in html, f"missing pair {plain}/{rw}"


def test_ward_selectors_are_scheme_scoped():
    html = HTML.read_text(encoding="utf-8")
    assert html.count('data-scheme-ward="cghs"') == 3
    assert html.count('data-scheme-ward="railway"') == 3
    assert html.count('data-scheme-dept="cghs"') == 6
    assert html.count('data-scheme-dept="railway"') == 6


def test_claim_factory_returns_scheme_specific_models():
    cghs = new_claim("cghs")
    railway = new_claim("railway")
    assert type(cghs) is CGHSClaim and cghs.scheme == "cghs"
    assert type(railway) is RailwayClaim and railway.scheme == "railway"
    assert railway.rate_catalogue_status == "pending_catalogue"


def test_railway_store_refuses_cghs_data():
    """CGHS rates must never enter the Railway store."""
    store = RailwayRateCatalogue()
    assert len(store) == 0
    assert store.status["status"] == "pending_catalogue"

    fake_cghs_row = {"scheme": "cghs", "code": "CN001", "rate_nabh_raw": "350"}
    try:
        store.import_records([fake_cghs_row], source_file="cghs_rates.json")
    except RateCatalogueError as exc:
        assert "railway" in str(exc)
    else:
        raise AssertionError("CGHS record import into Railway store must fail")

    # and loading a JSON not marked scheme='railway' must fail too
    import json
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump({"scheme": "cghs", "records": []}, fh)
        bad_path = fh.name
    try:
        RailwayRateCatalogue.load(Path(bad_path))
    except RateCatalogueError:
        pass
    else:
        raise AssertionError("loading a non-Railway catalogue must fail")


def test_cghs_and_railway_stores_are_separate_objects():
    cghs = CGHSRateCatalogue.load()
    railway = RailwayRateCatalogue()
    assert cghs.scheme == "cghs" and railway.scheme == "railway"
    assert len(cghs) == 1998 and len(railway) == 0
    assert cghs.status["count"] != railway.status["count"] or len(cghs) != len(railway)
