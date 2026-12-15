"""Phase 3 — CGHS portal paste + combined claim draft workflow (focused tests).

Scope (per Phase 3 brief):
  * raw pasted text preserved byte-exactly through parse -> save -> reload;
  * parsed rows carry source location + source text evidence;
  * unrecognized portal lines are retained verbatim, never discarded;
  * source conflict detection between portal paste and hospital extraction;
  * user corrections stored separately with originals untouched;
  * save + reload of one combined CGHS draft (extraction + portal + corrections);
  * CGHS / Railway isolation (no cross-scheme leakage).

IMPORTANT: no real CGHS portal sample exists in this project (documented in
PHASE_3_REPORT.md §2 and PROJECT_INPUT_AUDIT.md §8). All portal texts below
are clearly labelled SYNTHETIC fixtures exercising the parser *interface*;
they make no claim about the real portal's field formats. Tests that involve
extraction use the same labelled synthetic extraction payload shape as the
distributable Phase 2 tests.
"""

import json
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app.money import money_str
from app.portal import effective_total, parse_portal
from app.server import AppContext, create_server
from app.storage import ClaimStore

_dumps = json.dumps


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """Real HTTP server (same pattern as the other distributable tests)
    with an isolated claims dir so list assertions are deterministic."""
    ctx = AppContext()
    claims_base = pathlib.Path(tmp_path_factory.mktemp("portal-claims"))
    ctx.store = ClaimStore(base_dir=claims_base)
    srv = create_server(port=0, ctx=ctx)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    class _Resp:
        def __init__(self, status, body):
            self.status_code = status
            self._body = body

        def get_json(self):
            return json.loads(self._body) if self._body else {}

        def get_data(self, as_text=False):
            return self._body if as_text else self._body.encode("utf-8")

    class _Client:
        def _do(self, req):
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return _Resp(resp.status, resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                return _Resp(exc.code, exc.read().decode("utf-8"))

        def post(self, path, json=None):
            data = _dumps(json).encode("utf-8") if json is not None else b""
            req = urllib.request.Request(
                base + path, data=data,
                headers={"Content-Type": "application/json"}, method="POST")
            return self._do(req)

        def get(self, path):
            return self._do(urllib.request.Request(base + path, method="GET"))

    api = _Client()
    api.claims_base = claims_base
    try:
        yield api
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)

# ---------------------------------------------------------------------------
# Synthetic fixtures (SYNTHETIC — NOT a real portal export)
# ---------------------------------------------------------------------------

SYNTHETIC_PORTAL = (
    "SYNTHETIC PORTAL EXPORT - NOT A REAL CGHS SAMPLE\n"
    "Code\tDescription\tQty\tRate\tAmount\n"
    "SYN001\tSYNTHETIC INJECTION 500MG\t2\t100.00\t200.00\n"
    "SYN002\tSYNTHETIC TABLET 400MG\t10\t15.50\t155.00\n"
    "-- end of export --\n"
)
ROW_SUM = "355.00"  # 200.00 + 155.00


def make_extraction(service_amount: str = "1,600.00") -> dict:
    """Minimal synthetic extraction payload (same shape as Phase 2 tests)."""
    return {
        "scheme": "cghs",
        "source": {"filename": "SYNTHETIC.pdf"},
        "page_count": 2,
        "stats": {"department_count": 2, "item_count": 3},
        "patient": {"patient_name": "SYNTHETIC PATIENT", "uhid": "SYN-UHID-1"},
        "finance": {"service_amount": service_amount},
        "departments": [],
        "warnings": [
            {"code": "deposit_to_pay",
             "message": "synthetic warning for review-item coverage",
             "page": 1, "severity": "warning"}
        ],
    }


def save_cghs(client, portal_raw=SYNTHETIC_PORTAL, extraction=None,
              corrections=None, portal_corrections=None, finance=None, **extra):
    payload = {
        "scheme": "cghs",
        "title": "Phase 3 synthetic",
        "patient": {"patient_name": "SYNTHETIC PATIENT"},
        "portal_raw": portal_raw,
        "corrections": corrections or [],
    }
    if finance is not None:
        payload["finance"] = finance
    if extraction is not None:
        payload["extraction"] = extraction
    if portal_corrections is not None:
        payload["portal_corrections"] = portal_corrections
    payload.update(extra)
    res = client.post("/api/claims", json=payload)
    assert res.status_code in (200, 201), res.get_data(as_text=True)
    return res.get_json()


def load_claim(client, claim_id, scheme="cghs"):
    res = client.get(f"/api/claims/{scheme}/{claim_id}")
    assert res.status_code == 200, res.get_data(as_text=True)
    return res.get_json()   # claim document is the top-level response


# ---------------------------------------------------------------------------
# 1. Raw portal text preservation (byte-exact)
# ---------------------------------------------------------------------------

def test_raw_portal_text_preserved_byte_exact(client):
    # leading blanks, tabs, CRLF and trailing newline must all survive
    raw = " \r\n\t" + SYNTHETIC_PORTAL + " \r\n"
    saved = save_cghs(client, portal_raw=raw)
    assert saved["saved"] is True
    claim = load_claim(client, saved["claim_id"])
    stored = claim["portal_paste"]["raw_text"]
    assert stored == raw
    assert stored.encode("utf-8") == raw.encode("utf-8")


def test_parse_endpoint_returns_evidenced_rows(client):
    res = client.post("/api/portal/parse", json={"text": SYNTHETIC_PORTAL})
    assert res.status_code == 200
    doc = res.get_json()
    assert doc["parse_status"] == "parsed"
    assert doc["row_total"] == ROW_SUM
    assert len(doc["rows"]) == 2
    for row in doc["rows"]:
        assert row["line"] >= 1
        assert row["source_text"] and row["code"] in row["source_text"]
        assert row["confidence"] == "low"          # nothing real to base it on
        assert row["review"] is True               # every row needs review
        assert "amount_raw" in row


# ---------------------------------------------------------------------------
# 2. Evidence: source location + source text
# ---------------------------------------------------------------------------

def test_rows_carry_source_location_and_text(client):
    doc = client.post("/api/portal/parse", json={"text": SYNTHETIC_PORTAL}).get_json()
    lines = SYNTHETIC_PORTAL.splitlines()
    for row in doc["rows"]:
        src_line = lines[row["line"] - 1]
        assert row["source_text"] in src_line
        assert row["code"] in src_line and row["amount_raw"] in src_line
    # per-line evidence records exist for every input line
    assert len(doc["lines"]) == len(lines)
    assert [l["n"] for l in doc["lines"]] == list(range(1, len(lines) + 1))


# ---------------------------------------------------------------------------
# 3. Unrecognized content is never silently discarded
# ---------------------------------------------------------------------------

def test_unrecognized_lines_retained_verbatim(client):
    doc = client.post("/api/portal/parse", json={"text": SYNTHETIC_PORTAL}).get_json()
    unrec = doc["unrecognized"]
    texts = [u["text"] for u in unrec]
    assert "SYNTHETIC PORTAL EXPORT - NOT A REAL CGHS SAMPLE" in texts
    assert "-- end of export --" in texts
    assert doc["unparsed_lines"] == len(unrec) == 2
    # header line classified, not lost either
    header = [l for l in doc["lines"] if l["status"] == "header"]
    assert len(header) == 1 and header[0]["n"] == 2
    # every input line has a classification; none vanish
    assert sum(1 for l in doc["lines"] if l["status"] == "unrecognized") == 2
    # row total counts only rows (footer/preview never contribute)
    assert doc["row_total"] == ROW_SUM

    # retained through save + reload as well
    saved = save_cghs(client)
    claim = load_claim(client, saved["claim_id"])
    saved_texts = [u["text"] for u in claim["portal_paste"]["unrecognized"]]
    assert saved_texts == texts


# ---------------------------------------------------------------------------
# 4. Source conflict detection (portal vs hospital extraction)
# ---------------------------------------------------------------------------

def test_source_conflict_detected_and_labelled(client):
    saved = save_cghs(client, extraction=make_extraction("1,600.00"),
                      finance={"service_amount": "1,600.00"})
    claim = load_claim(client, saved["claim_id"])
    conflicts = claim["source_conflicts"]
    assert len(conflicts) == 1
    c = conflicts[0]
    assert c["status"] == "open"
    assert c["key"] == "portal_total_vs_hospital_service"
    assert c["label"] == "Portal claim total vs hospital bill service amount"
    assert c["portal_value"] == ROW_SUM
    assert "portal paste" in c["portal_source"]
    assert c["hospital_value"] == "1,600.00"
    assert "Hospital bill extraction" in c["hospital_source"]
    # save response also reports them for the UI
    assert saved["source_conflicts"] == conflicts


def test_no_conflict_when_values_agree(client):
    saved = save_cghs(client, extraction=make_extraction(ROW_SUM),
                      finance={"service_amount": ROW_SUM})
    claim = load_claim(client, saved["claim_id"])
    assert claim["source_conflicts"] == []


def test_conflict_review_recorded_and_preserved(client):
    key = "source_conflict:portal_total_vs_hospital_service"
    saved = save_cghs(
        client,
        extraction=make_extraction("1,600.00"),
        finance={"service_amount": "1,600.00"},
        corrections=[{"field": key, "original": ROW_SUM,
                      "value": "portal row sum accepted as claim body", "at": "2026-12-11T00:00:00Z"}],
    )
    claim = load_claim(client, saved["claim_id"])
    conflicts = claim["source_conflicts"]
    assert len(conflicts) == 1
    c = conflicts[0]
    assert c["status"] == "reviewed"
    assert c["resolution"]["at"] == "2026-12-11T00:00:00Z"
    assert c["resolution"]["value"] == "portal row sum accepted as claim body"
    # both original values still present after review
    assert c["portal_value"] == ROW_SUM
    assert c["hospital_value"] == "1,600.00"
    assert claim["corrections"][0]["field"] == key


# ---------------------------------------------------------------------------
# 5. User corrections: stored separately, originals untouched
# ---------------------------------------------------------------------------

def test_portal_correction_applied_original_untouched(client):
    corr = [{"target": "rows[0].amount", "value": "250.00"}]
    saved = save_cghs(client, portal_corrections=corr)
    claim = load_claim(client, saved["claim_id"])
    paste = claim["portal_paste"]
    # correction recorded with its result
    assert len(paste["corrections"]) == 1
    entry = paste["corrections"][0]
    assert entry["target"] == "rows[0].amount"
    assert entry["original"] == "200.00"
    assert entry["value"] == "250.00"
    assert entry["applied"] is True
    # original parsed values NEVER mutated — corrections are separate
    assert paste["rows"][0]["amount_raw"] == "200.00"    # original parsed value
    assert SYNTHETIC_PORTAL.splitlines()[2] in paste["rows"][0]["source_text"]
    assert paste["rows"][0]["amount"] == 200.0
    assert paste["row_total"] == ROW_SUM                 # original sum untouched
    # corrected view is computed on demand from the stored corrections
    assert money_str(effective_total(paste)) == "405.00"  # 250.00 + 155.00


def test_portal_parse_endpoint_reapplies_corrections(client):
    res = client.post("/api/portal/parse", json={
        "text": SYNTHETIC_PORTAL,
        "portal_corrections": [{"target": "rows[1].amount", "value": "160.00"}],
    })
    doc = res.get_json()
    assert doc["corrections"][0]["applied"] is True
    assert doc["corrections"][0]["original"] == "155.00"
    assert doc["row_total"] == ROW_SUM               # originals never mutated
    # corrected view available on demand (200.00 + 160.00)
    assert money_str(effective_total(doc)) == "360.00"
    assert doc["rows"][1]["amount_raw"] == "155.00"  # stored row untouched


def test_invalid_correction_target_kept_not_applied(client):
    res = client.post("/api/portal/parse", json={
        "text": SYNTHETIC_PORTAL,
        "portal_corrections": [{"target": "rows[9].amount", "value": "1.00"}],
    })
    doc = res.get_json()
    entry = doc["corrections"][0]
    assert entry["applied"] is False
    assert entry.get("original") is None
    assert "not present" in entry.get("note", "")
    assert doc["row_total"] == ROW_SUM
    assert money_str(effective_total(doc)) == ROW_SUM


# ---------------------------------------------------------------------------
# 6. Save + reload of the combined CGHS draft (one draft, no silent replace)
# ---------------------------------------------------------------------------

def test_combined_draft_save_and_reload(client):
    saved = save_cghs(
        client,
        extraction=make_extraction("1,600.00"),
        finance={"service_amount": "1,600.00"},
        corrections=[{"field": "patientName", "original": "SYNTHETIC PATIENT",
                      "value": "SYNTHETIC PATIENT CORRECTED", "at": "2026-12-11T00:00:00Z"}],
        portal_corrections=[{"target": "rows[0].amount", "value": "250.00"}],
    )
    claim = load_claim(client, saved["claim_id"])

    # all three sources present in ONE draft
    assert claim["scheme"] == "cghs"
    assert claim["portal_paste"]["raw_text"] == SYNTHETIC_PORTAL  # portal body intact
    assert claim["extraction"]["patient"]["patient_name"] == "SYNTHETIC PATIENT"
    assert claim["extraction"]["finance"]["service_amount"] == "1,600.00"
    assert claim["extraction"]["stats"]["department_count"] == 2
    # nothing replaced: portal row data kept alongside hospital finance
    assert claim["portal_paste"]["row_total"] == ROW_SUM
    assert claim["finance"]["service_amount"] == "1,600.00"
    # correction history intact (form correction + portal correction)
    fields = [c["field"] for c in claim["corrections"]]
    assert "patientName" in fields
    assert claim["portal_paste"]["corrections"][0]["value"] == "250.00"
    assert claim["portal_paste"]["corrections"][0]["original"] == "200.00"
    # source conflict still reported after reload
    assert [c["key"] for c in claim["source_conflicts"]] == ["portal_total_vs_hospital_service"]
    # warning from extraction preserved as a review item
    assert any(w["code"] == "deposit_to_pay" for w in claim["extraction"]["warnings"])


def test_combined_draft_stored_encrypted(client):
    saved = save_cghs(client, extraction=make_extraction("1,600.00"))
    path = pathlib.Path(client.claims_base) / "cghs" / f"{saved['claim_id']}.json"
    assert path.exists()
    text = path.read_text(encoding="utf-8")
    doc = json.loads(text)
    # AES-256-GCM envelope present; no plaintext portal/patient text beside it
    assert doc["__gcs_enc"] == 1 and doc["alg"] == "A256GCM"
    assert doc["ct"] and doc["nonce"] and doc["claim_id"] == saved["claim_id"]
    assert SYNTHETIC_PORTAL.splitlines()[0] not in text
    assert "SYNTHETIC PATIENT" not in text
    assert text.count('"nonce"') == 1 and text.count('"ct"') == 1


# ---------------------------------------------------------------------------
# 7. CGHS / Railway isolation
# ---------------------------------------------------------------------------

def test_cghs_and_railway_claims_isolated(client):
    # a CGHS draft exists
    saved = save_cghs(client)
    claim_id = saved["claim_id"]
    # railway list does not contain it
    rail = client.get("/api/claims?scheme=railway").get_json()
    assert rail["claims"] == []
    # saving a railway draft does not touch the CGHS draft
    res = client.post("/api/claims", json={
        "scheme": "railway", "title": "Railway isolation check",
        "patient": {"patient_name": "RAILWAY ONLY"},
        "portal_raw": "RAILWAY PORTAL TEXT",
    })
    assert res.status_code in (200, 201)
    rail_id = res.get_json()["claim_id"]
    rail_claim = load_claim(client, rail_id, scheme="railway")
    assert rail_claim["scheme"] == "railway"
    assert rail_claim["patient"]["patient_name"] == "RAILWAY ONLY"
    # Phase 9.5 Section D: Railway has no portal-paste step — any
    # portal_raw sent for a Railway claim is ignored (CGHS above is
    # unchanged and still stores its paste byte-exact).
    assert rail_claim["portal_paste"] is None
    assert rail_claim["extraction"] is None
    # CGHS draft unchanged and still listed only under cghs
    cghs_ids = [c["claim_id"] for c in client.get("/api/claims?scheme=cghs").get_json()["claims"]]
    assert claim_id in cghs_ids
    unchanged = load_claim(client, claim_id)
    assert unchanged["portal_paste"]["raw_text"] == SYNTHETIC_PORTAL
    assert unchanged["patient"]["patient_name"] == "SYNTHETIC PATIENT"
    # railway list still free of CGHS ids
    rail_ids = [c["claim_id"] for c in client.get("/api/claims?scheme=railway").get_json()["claims"]]
    assert claim_id not in rail_ids


# ---------------------------------------------------------------------------
# 8. Parser honesty (interface until a real sample exists)
# ---------------------------------------------------------------------------

def test_parser_status_honest_and_no_invented_fields(client):
    # labelled synthetic text with junk lines -> rows parsed, junk retained,
    # nothing invented
    messy = "SYNTHETIC (preview)\nCode\tDescription\tQty\tRate\tAmount\nSYN001\tX\t1\t1.00\t1.00\n??\n"
    doc = client.post("/api/portal/parse", json={"text": messy}).get_json()
    assert doc["parse_status"] == "parsed"
    assert doc["fields"] == []                       # no scalar field mapping invented
    assert doc["mapping_status"] == "awaiting_sample"
    assert doc["row_total"] == "1.00"
    # the two junk lines are retained verbatim, not dropped
    assert sorted(u["text"] for u in doc["unrecognized"]) == ["??", "SYNTHETIC (preview)"]
    # fully unrecognized text -> no_rows status, zero rows, text retained
    doc2 = client.post("/api/portal/parse", json={"text": "hello\nworld\n"}).get_json()
    assert doc2["parse_status"] == "no_rows"
    assert doc2["rows"] == []
    assert doc2["fields"] == []
    assert [u["text"] for u in doc2["unrecognized"]] == ["hello", "world"]
    # empty text -> not_parsed, not an error
    doc3 = client.post("/api/portal/parse", json={"text": ""}).get_json()
    assert doc3["parse_status"] == "not_parsed"
    assert doc3["rows"] == [] and doc3["unrecognized"] == []


def test_parse_endpoint_rejects_oversized_and_wrong_types(client):
    assert client.post("/api/portal/parse", json={"text": "x" * (1024 * 1024 + 1)}).status_code == 413
    assert client.post("/api/portal/parse", json={"text": ["not", "a", "string"]}).status_code == 400
    assert client.post("/api/portal/parse", json={}).status_code == 400


# ---------------------------------------------------------------------------
# 9. Parser unit checks (in-process, clearly synthetic fixtures)
# ---------------------------------------------------------------------------

def test_parser_unit_row_sum_via_decimal():
    doc = parse_portal(SYNTHETIC_PORTAL)
    assert doc["row_total"] == ROW_SUM
    assert doc["row_total"] == money_str(doc["row_total"])


def test_parser_unit_no_duplicate_field_sources():
    """Each value has exactly one source — portal rows never merged into
    scalar fields (mapping awaits a real sample), so no field duplication."""
    doc = parse_portal(SYNTHETIC_PORTAL)
    assert doc["fields"] == []
    for row in doc["rows"]:
        assert set(row) >= {"code", "amount", "line", "source_text"}
