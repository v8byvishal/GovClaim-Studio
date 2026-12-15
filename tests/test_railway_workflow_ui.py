"""Phase 9.5 Section D focused test 10 — the Railway screen no longer
requires (or contains) a portal paste step, while the CGHS portal
workflow stays untouched.

Static assertions over the shipped UI (browser automation is not
available in this environment): element IDs, workflow steps and copy.
"""
from __future__ import annotations

import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = (REPO_ROOT / "app" / "static" / "index.html").read_text(
    encoding="utf-8")


def _section(start_id: str, end_id: str) -> str:
    start = HTML.index(f'id="{start_id}"')
    end = HTML.index(f'id="{end_id}"')
    assert start < end
    return HTML[start:end]


def test_railway_screen_has_no_portal_paste_or_parser_requirement():
    railway = _section("page-railway", "page-saved")

    # removed: portal textarea, Parse preview, clear, row preview
    for gone in ('id="rwPortalPaste"', 'id="rwParsePaste"',
                 'id="rwClearPaste"', 'id="rwPortalRows"',
                 'id="rwPortalPreview"', 'id="rwPortalFeedback"',
                 'class="portal-area" id="rwPortalPaste"',
                 "AWAITING RAILWAY PORTAL SAMPLE"):
        assert gone not in railway, gone
    # no portal-paste wording remains on the Railway screen
    assert "Parse preview" not in railway
    assert "paste claim rows copied from a Railway portal" not in railway
    assert "Main claim rows" not in railway

    # the 4-step workflow replaces the portal step
    assert "Hospital Bill" in railway
    assert "Department Review" in railway
    assert "Codes &amp; Corrections" in railway \
        or "Codes & Corrections" in railway
    assert "Final Bill" in railway
    assert "no portal paste required" in railway.lower() \
        or "no portal paste step" in railway.lower()

    # step 3/4 actions exist
    assert "Generate Final Railway Bill" in railway
    assert "Add New Item / Code" in railway
    assert 'id="rwFinalBillBtn"' in railway
    assert 'id="rwAddItemBtn"' in railway
    assert "correct" in railway.lower() and "void" in railway.lower()
    # review copy never requires portal text
    assert "portal and catalogue" not in railway


def test_cghs_portal_workflow_is_unchanged():
    cghs = _section("page-cghs", "page-railway")
    # CGHS keeps its portal paste textarea + Parse preview + evidence UI
    assert 'id="portalPaste"' in cghs
    assert 'id="parsePaste"' in cghs
    assert 'id="clearPaste"' in cghs
    assert 'id="portalRows"' in cghs
    assert "Parse preview" in cghs
    assert "conservative" in cghs.lower() or "portal" in cghs.lower()
    # CGHS workflow keeps its own portal step (unchanged from Phase 3)
    assert "Portal data" in cghs or "Portal paste" in cghs \
        or "portal" in cghs.lower()


def test_settings_screen_exposes_admin_local_rates_letterhead():
    settings = HTML  # the Settings section lives in page-settings
    for marker in (
        'id="adminCard"', 'id="adminSetupBtn"', 'id="adminEnableBtn"',
        'id="adminChangePinBtn"', 'id="adminLockBtn"',
        'id="ovrRows"', 'id="ovrAddBtn"',
        "Original catalogue rate", "Approved override rate",
        "Approval status", "Lock status",
        "no default PIN exists",
        'id="localRatesCard"', 'id="lrRows"', 'id="lrAddBtn"',
        "PASS-THROUGH", "FIXED (qty × rate)",
        "starts empty",
        'id="letterheadCard"', 'id="lhTop"', 'id="lhBottom"',
        'id="lhLeft"', 'id="lhRight"',
        "Standard letterhead (60/20/12/12)", "Short letterhead (top 45)",
        "Plain paper (top 15)",
        "Save Margin Settings", "Test Print Preview", "Reset Defaults",
        "Reserved letterhead area", "Printable content area",
        "Live A4 preview",
    ):
        assert marker in settings, marker
    # the UI never displays a default PIN like 2580
    assert "2580" not in HTML


def test_railway_workflow_scripts_do_not_call_the_cghs_parser_for_railway():
    # the removed railway branch of the parse handler is gone; the CGHS
    # handler remains and never runs for the railway scheme
    assert "CGHS mappings are never applied to Railway" not in HTML
    assert "AWAITING RAILWAY PORTAL SAMPLE" not in HTML
    assert "rwPortalPaste" not in HTML
    # save payload still carries portal_raw for CGHS only
    assert "portal_raw" in HTML
    assert "railway_manual_items" in HTML
    assert "railway_corrections" in HTML
    assert "railway_voids" in HTML
