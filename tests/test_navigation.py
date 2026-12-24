"""Phase 2 test: reference workspace layout, scheme switch and wiring."""
import re
from pathlib import Path

HTML = Path(__file__).resolve().parent.parent / "app" / "static" / "index.html"


def _html() -> str:
    return HTML.read_text(encoding="utf-8")


def test_reference_two_column_layout_and_sticky_header():
    html = _html()
    assert "grid-template-columns:290px minmax(0,1fr)" in html
    assert "background:#0b4f4d" in html and "position:sticky;top:0" in html
    assert "#e9eeee" in html and "#ffd166" in html
    assert '<header>' in html and '<aside id="aside">' in html
    assert '<section id="section">' in html
    assert 'id="final-bill"' in html      # live Final Bill rendered from backend data


def test_single_scheme_active_and_owner_identity():
    html = _html()
    assert 'data-s="CGHS" class="on"' in html
    assert 'data-s="Railway">Railway' in html
    assert "Vishal Chauhan · OWNER · ADMIN" in html
    assert 'id="owner"' in html
    assert 'type="password"' not in html
    assert "Enter PIN" not in html and "hardcoded" not in html


def test_workspace_controls_present():
    html = _html()
    for marker in (
        'id="w"', 'id="c"', 'id="q"', 'id="add"', 'id="pt"',
        'id="parse"', 'id="load"', 'id="fq"', 'id="mn"', 'id="mq"',
        'id="mr"', 'id="mi"', 'id="sq"', 'id="un"', 'id="sv"',
        'id="pr"', 'id="pdf"', 'id="vw"', 'id="cv"', 'id="ps"',
    ):
        assert marker in html, f"missing workspace control {marker}"


def test_navigation_wiring_present():
    html = _html()
    assert "querySelectorAll('button[data-s]')" in html
    assert "const $=q=>document.querySelector(q)" in html
    assert "data-open=" in html
    assert "data-st=" in html
    assert "@media print" in html
    assert "@media(max-width:750px)" in html


def test_save_and_pdf_actions_use_real_endpoints():
    html = _html()
    assert "api('claims'" in html
    assert "'/api/bill/pdf'" in html
    assert "api('bill/preview'" in html
    assert "Encrypted claim saving will be connected" not in html


def test_ward_notes_document_direct_master_rates():
    html = _html()
    assert "Exact selected-ward master rate" in html
    assert "no CGHS fallback" in html
    assert "WARD_MULTIPLIERS" not in html
    assert "× 1.10" not in html and "× 1.15" not in html
