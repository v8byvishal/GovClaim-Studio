"""Phase 1 test: UI screen inventory, navigation wiring, single active page."""
import re
from pathlib import Path

HTML = Path(__file__).resolve().parent.parent / "app" / "static" / "index.html"

EXPECTED_SCREENS = ("cghs", "railway", "saved", "settings")


def _html() -> str:
    return HTML.read_text(encoding="utf-8")


def test_all_four_screens_exist():
    html = _html()
    for screen in EXPECTED_SCREENS:
        assert f'id="page-{screen}"' in html, f"missing screen page-{screen}"


def test_only_one_screen_active_on_load():
    """Regression: the starter loaded both scheme pages with .active."""
    html = _html()
    active_sections = re.findall(r'<section class="[^"]*active[^"]*" id="page-(\w+)"', html)
    active_sections += re.findall(r'id="page-(\w+)"[^>]*class="[^"]*active', html)
    assert active_sections == ["cghs"], f"expected only page-cghs active, got {active_sections}"


def test_nav_buttons_cover_all_screens():
    html = _html()
    nav_pages = re.findall(r'<button class="nav-btn[^"]*" data-page="(\w+)"', html)
    assert nav_pages == list(EXPECTED_SCREENS)


def test_navigation_wiring_present():
    html = _html()
    # main navigation handler + breadcrumb update + jump buttons
    assert "querySelectorAll('[data-page]')" in html
    assert "$('breadcrumb').textContent" in html
    assert 'data-jump="cghs"' in html


def test_generate_claim_enabled_on_both_schemes():
    """Phase 9 rename: Finalize Draft PDF is a real, enabled action on
    both scheme screens (element ids stay exactly as Phase 1 named
    them; Phase 9 renamed the label so no draft implies official
    submission format)."""
    html = _html()
    for btn_id in ("generateClaim", "rwGenerateClaim"):
        match = re.search(rf'<button[^>]*id="{btn_id}"[^>]*>([^<]*)', html)
        assert match, f"missing {btn_id}"
        assert "disabled" not in match.group(0), \
            f"{btn_id} must be enabled now that the PDF backend exists"
        assert match.group(1).strip() == "Finalize Draft PDF", match.group(1)
    # both draft actions exist per scheme
    assert html.count("Preview Draft PDF") == 2
    assert html.count("Finalize Draft PDF") == 2
    # the pre-rename label must be gone everywhere
    assert "Finalize Claim PDF" not in html
    # endpoints wired
    assert "/pdf/preview" in html
    assert "/pdf/finalize" in html


def test_no_placeholder_save_toasts():
    """Save operations must be real (wired to the local data service),
    not placeholder alerts."""
    html = _html()
    assert "Encrypted claim saving will be connected" not in html
    assert "Encrypted draft saving will be connected" not in html
    assert "window.GCS.saveDraft(scheme)" in html


def test_ward_notes_keep_procedure_only_language():
    """Ward notes still document the rules but no calculation exists in Phase 1."""
    html = _html()
    assert "× 1.10" in html and "× 1.15" in html and "× 1.00" in html
    assert "Medicines and consumables remain unchanged" in html
    # no multiplier arithmetic implemented in the UI yet
    assert "1.10*" not in html.replace(" ", "")
