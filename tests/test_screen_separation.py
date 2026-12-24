"""Phase 1 test: CGHS / Railway screen and data-model separation."""
import re
from pathlib import Path

from app.catalogue import CGHSRateCatalogue, RailwayRateCatalogue, RateCatalogueError
from app.models import CGHSClaim, RailwayClaim, new_claim

HTML = Path(__file__).resolve().parent.parent / "app" / "static" / "index.html"


def test_scheme_state_is_isolated_in_phase2_workspace():
    html = HTML.read_text(encoding="utf-8")
    assert "let S={CGHS:blank(),Railway:blank()},s='CGHS'" in html
    assert "isRail()" in html
    assert "api('rates/quote',{scheme:'cghs'" in html
    assert "Railway pending_catalogue — code calculations disabled." in html
    assert "no CGHS fallback" in html


def test_scheme_scoped_controls_exist():
    html = HTML.read_text(encoding="utf-8")
    for marker in ('data-s="CGHS"', 'data-s="Railway"', 'id="w"',
                   'id="pt"', 'id="parse"', 'id="load"', 'id="sv"', 'id="pdf"'):
        assert marker in html, f"missing control {marker}"


def test_ward_selectors_are_scheme_scoped():
    html = HTML.read_text(encoding="utf-8")
    assert html.count('value="general"') == 1
    assert html.count('value="semi"') == 1
    assert html.count('value="private"') == 1
    assert "$('#w').disabled=disabled" in html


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

    fake_cghs_row = {"scheme": "cghs", "code": "CN001", "rate_general_raw": "350.00"}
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
    assert len(cghs) == 2594 and len(railway) == 0
    assert cghs.status["count"] != railway.status["count"] or len(cghs) != len(railway)
