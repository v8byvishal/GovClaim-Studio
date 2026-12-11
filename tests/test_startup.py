"""Phase 1 test: application startup (server serves UI + API)."""
import json
import threading
import urllib.request

import pytest

from app.server import AppContext, create_server


@pytest.fixture(scope="module")
def server():
    srv = create_server(host="127.0.0.1", port=0)  # ephemeral port
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)


def _get(url):
    with urllib.request.urlopen(url, timeout=10) as resp:
        return resp.status, resp.read().decode("utf-8")


def test_server_starts_and_serves_ui(server):
    base = f"http://127.0.0.1:{server.server_address[1]}"
    status, body = _get(base + "/")
    assert status == 200
    assert "GovClaim Studio" in body
    assert 'id="page-cghs"' in body


def test_health_endpoint_reports_phase1(server):
    base = f"http://127.0.0.1:{server.server_address[1]}"
    status, body = _get(base + "/api/health")
    assert status == 200
    data = json.loads(body)
    assert data["status"] == "ok"
    assert data["phase"] == 1
    assert data["cghs_catalogue"]["count"] == 1998
    assert data["cghs_catalogue"]["base_rate_column"] is None
    assert data["railway_catalogue"]["status"] == "pending_catalogue"
    assert data["railway_catalogue"]["count"] == 0


def test_catalogue_endpoints(server):
    base = f"http://127.0.0.1:{server.server_address[1]}"
    status, body = _get(base + "/api/catalogue/cghs")
    assert status == 200
    cghs = json.loads(body)
    assert cghs["count"] == 1998
    assert cghs["columns"] == ["rate_non_nabh", "rate_nabh", "rate_super_speciality"]
    assert cghs["base_rate_column"] is None
    assert cghs["ward_multiplier_applied"] is False

    status, body = _get(base + "/api/catalogue/railway")
    assert status == 200
    railway = json.loads(body)
    assert railway["status"] == "pending_catalogue"
    assert railway["count"] == 0


def test_save_and_list_claim_roundtrip(server):
    """POST a draft, list it, then clean up — proves real saving (no fake toasts)."""
    base = f"http://127.0.0.1:{server.server_address[1]}"
    # Synthetic fixture only — no real patient data in distributable tests.
    payload = {
        "scheme": "cghs",
        "title": "TEST · TEST-BILL-0001",
        "ward_category": "semi",
        "patient": {"patient_name": "SYNTHETIC TEST PATIENT",
                    "ip_number": "TESTIP000001"},
        "bill": {"bill_number": "TEST-BILL-0001", "bill_date_raw": "01-Jan-2000"},
        "finance": {"service_amount": "1,000.00", "net_payable": "950.00"},
        "portal_raw": "RAW PORTAL TEXT — preserved verbatim",
    }
    req = urllib.request.Request(
        base + "/api/claims",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        assert resp.status == 201
        saved = json.loads(resp.read().decode("utf-8"))
    assert saved["saved"] is True
    assert saved["scheme"] == "cghs"

    status, body = _get(base + "/api/claims?scheme=cghs")
    assert status == 200
    claims = json.loads(body)["claims"]
    match = [c for c in claims if c["claim_id"] == saved["claim_id"]]
    assert match, "saved claim must appear in the scheme listing"

    # scheme separation: the CGHS draft must not appear under Railway
    status, body = _get(base + "/api/claims?scheme=railway")
    railway_ids = [c["claim_id"] for c in json.loads(body)["claims"]]
    assert saved["claim_id"] not in railway_ids

    # cleanup test artifact
    from app.storage import ClaimStore
    ClaimStore().delete("cghs", saved["claim_id"])
