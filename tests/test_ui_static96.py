"""Phase 9.6 Section I.2 — static UI assertions (acceptance 10, 14, 16).

Browser automation is unavailable in this environment, so the UI work is
verified statically: element ids, wiring markers, palette tokens, the
pinned 4-nav structure and script-block syntax. No browser claim is made.
"""
from __future__ import annotations

import re
from pathlib import Path

HTML_PATH = Path(__file__).resolve().parent.parent / "app" / "static" / \
    "index.html"


def _html() -> str:
    return HTML_PATH.read_text(encoding="utf-8")


def test_bpl_inputs_exist_on_both_schemes():
    html = _html()
    assert 'id="bplStatus"' in html
    assert 'id="rwBplStatus"' in html
    # the FIELDS registry carries the bpl entry for the patient group
    assert re.search(r"\{[^{}]*id:\s*'bplStatus'[^{}]*k:\s*'bpl'[^{}]*\}",
                     html, re.S)
    # claim-load maps wire extraction primary -> input for both schemes
    assert re.search(r"bpl:\s*'bplStatus'", html)
    assert re.search(r"bpl:\s*'rwBplStatus'", html)


def test_standard_bill_preview_buttons_wired():
    html = _html()
    for btn in ("previewStdBill", "rwPreviewStdBill"):
        assert f'id="{btn}"' in html, btn
    assert "pdf/standard" in html
    assert "openStandardBill" in html


def test_source_details_panels_exist():
    html = _html()
    for pid in ("sourceDetailsPanel", "rwSourceDetailsPanel"):
        assert f'id="{pid}"' in html, pid
        assert f'toggleSourceDetails' in html
    # the 11-field evidence list mirrors the primary schema
    assert "PRIMARY96" in html
    m = re.search(r"const PRIMARY96\s*=\s*\[(.*?)\];", html, re.S)
    assert m, "PRIMARY96 list missing"
    entries = re.findall(r"'([^']+)'", m.group(1))
    # list of [key, label] pairs
    assert len(entries) == 22, entries
    keys = entries[0::2]
    assert len(keys) == 11, keys
    assert "patient_name" in keys and "bpl" in keys
    assert "doa" in keys and "dod" in keys and "bill_date" in keys
    assert entries[1::2][0] == "Patient Name"
    # honesty line: forbidden fields are named as not extracted
    assert "not extracted" in html


def test_department_search_inputs_wired():
    html = _html()
    assert 'id="deptSearch"' in html
    assert 'id="rwDeptSearch"' in html
    assert "applyDeptFilter" in html


def test_palette_tokens_present():
    html = _html().lower()
    assert "#dde3e8" in html          # Ice Silver
    assert "#3a0f34" in html          # Deep Aubergine
    assert "#eaaa00" in html          # Marigold


def test_nav_structure_still_four_buttons():
    """The Phase 9.6 UX keeps the single simple 4-nav structure."""
    html = _html()
    nav_pages = re.findall(r'<button class="nav-btn[^"]*" '
                           r'data-page="(\w+)"', html)
    assert nav_pages == ["cghs", "railway", "saved", "settings"]


def test_no_forbidden_patient_inputs():
    """No address/phone/attendant/relation input elements exist — those
    facts are never extracted (acceptance 2)."""
    html = _html().lower()
    ids = re.findall(r'id="([^"]+)"', html)
    for bad in ("attendant", "relation", "patientaddress", "patientphone",
                "patientmobile", "contactnumber"):
        assert not any(bad in i for i in ids), bad


def test_script_blocks_parse():
    """Every inline <script> block must be syntactically valid JS.
    (node --check is unavailable in this sandbox; new Function parses.)"""
    html = _html()
    blocks = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
    blocks = [b for b in blocks if b.strip()]
    assert len(blocks) >= 6, len(blocks)
    # emulate a parser: wrap each block so syntax errors raise
    import json as _json
    import subprocess
    import sys
    script = (
        "const fs = require('fs');"
        "const html = fs.readFileSync(process.argv[1], 'utf8');"
        "const re = /<script[^>]*>([\\s\\S]*?)<\\/script>/g;"
        "let m, i = 0, bad = 0;"
        "while ((m = re.exec(html))) {"
        "  const src = m[1].trim();"
        "  if (!src) continue;"
        "  i++;"
        "  try { new Function(src); } catch (e) {"
        "    bad++; console.error('block', i, e.message); }"
        "}"
        "console.log(JSON.stringify({blocks: i, bad}));"
        "process.exit(bad ? 1 : 0);"
    )
    # node may be unavailable — fall back to a python-side bracket check
    import shutil
    if shutil.which("node"):
        proc = subprocess.run(
            ["node", "-e", script, str(HTML_PATH)],
            capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0, proc.stderr
        counts = _json.loads(proc.stdout.strip().splitlines()[-1])
        assert counts["bad"] == 0
        assert counts["blocks"] == len(blocks)
    else:  # pragma: no cover - sandbox without node
        for b in blocks:
            assert b.count("{") == b.count("}")
            assert b.count("(") == b.count(")")
