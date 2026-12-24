"""Phase 3.3 security, privacy and vendor-license closure regression tests.

Synthetic fixtures only. Exercises real HTTP endpoints with a real
Owner/Admin session — no authentication bypass is installed in the server.
"""
from __future__ import annotations

import hashlib
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from app.auth import (ABSOLUTE_TTL_SECONDS, CSRF_HEADER, IDLE_TTL_SECONDS,
                      SESSION_COOKIE, OwnerAuth)
from app.server import create_server
from app.storage import CLAIMS_DIR, ClaimStore
from tests.auth_helper import (TEST_OWNER_PASSPHRASE, login_headers,
                               make_test_auth, make_test_server)

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "app" / "static" / "vendor" / "pdfjs"
IDENTIFIERS = ("SYNTHETIC SECURITY AUDIT PATIENT", "SYN-SEC-UHID",
               "SYN-SEC-IP", "SYN-SEC-BILL/1")


def _payload(**over):
    base = {
        "scheme": "cghs",
        "title": "SYNTHETIC SECURITY AUDIT",
        "ward_category": "general",
        "patient": {"patient_name": IDENTIFIERS[0], "uhid": IDENTIFIERS[1],
                    "ip_number": IDENTIFIERS[2]},
        "bill": {"bill_number": IDENTIFIERS[3]},
        "code_rows": [{"code": "WC001", "qty": "2", "section": "payer",
                       "billed_amount": "3,000.00", "source": "synthetic"}],
        "manual_items": [],
        "corrections": [],
    }
    base.update(over)
    return base


def _req(base, method, route, body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    h = dict(headers or {})
    if data is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(base + route, data=data, method=method,
                                 headers=h)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


@pytest.fixture(scope="module")
def secure_env():
    srv = make_test_server(port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield base, srv
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)


@pytest.fixture(scope="module")
def saved_claim(secure_env):
    base, _ = secure_env
    headers = login_headers(base)
    st, raw, _ = _req(base, "POST", "/api/claims", _payload(), headers)
    assert st == 201 and json.loads(raw)["saved"] is True
    cid = json.loads(raw)["claim_id"]
    yield cid
    try:
        ClaimStore().delete("cghs", cid)
    except Exception:
        pass


# 1 — /api/claims?format=list authentication (critical defect) -------------
def test_a_unauthenticated_saved_claim_routes_are_blocked(secure_env, saved_claim):
    base, _ = secure_env
    routes = [
        "/api/claims?format=list",
        "/api/claims?scheme=cghs",
        "/api/claims?format=list&q=SYNTHETIC+SECURITY",
        f"/api/claims/cghs/{saved_claim}",
        f"/api/claims/{saved_claim}",
        f"/api/claims/cghs/{saved_claim}/revisions",
        f"/api/claims/cghs/{saved_claim}/revisions/1",
        f"/api/claims/cghs/{saved_claim}/bill/pdf",
        f"/api/claims/cghs/{saved_claim}/pdf/preview",
        f"/api/claims/railway/{saved_claim}",
    ]
    for route in routes:
        st, raw, _ = _req(base, "GET", route)
        body = json.loads(raw)
        assert st == 401, (route, st, raw[:160])
        assert body.get("auth_required") is True
        for token in IDENTIFIERS:
            assert token.encode() not in raw, (route, token)
        assert b"/home/user" not in raw and b"data/claims" not in raw
    st, raw, _ = _req(base, "DELETE", f"/api/claims/cghs/{saved_claim}")
    assert st == 401 and json.loads(raw).get("auth_required") is True
    st, raw, _ = _req(base, "POST", "/api/claims", _payload())
    assert st == 401 and json.loads(raw).get("auth_required") is True


def test_b_public_configuration_has_no_patient_data(secure_env, saved_claim):
    base, _ = secure_env
    for route in ("/", "/api/health", "/api/settings",
                  "/api/catalogue/cghs", "/api/catalogue/railway",
                  "/api/auth/session"):
        st, raw, headers = _req(base, "GET", route)
        assert st == 200, (route, st)
        for token in IDENTIFIERS:
            assert token.encode() not in raw, (route, token)
        assert headers.get("X-Content-Type-Options") == "nosniff"
        assert headers.get("X-Frame-Options") == "DENY"
        assert headers.get("Referrer-Policy") == "no-referrer"


# 2 — Login, cookie, CSRF, scheme isolation -------------------------------
def test_c_login_cookie_csrf_and_positive_owner_read(secure_env, saved_claim):
    base, _ = secure_env
    st, raw, _ = _req(base, "POST", "/api/auth/login",
                      {"passphrase": "WRONG-PASSPHRASE"})
    assert st == 401 and json.loads(raw).get("auth_required") is True
    st, raw, _ = _req(base, "POST", "/api/auth/login", {})
    assert st == 400
    st, cookie_raw, headers = _req(base, "POST", "/api/auth/login",
                                   {"passphrase": TEST_OWNER_PASSPHRASE})
    assert st == 200
    cookie = headers.get("Set-Cookie", "")
    assert SESSION_COOKIE + "=" in cookie
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    login = json.loads(cookie_raw)
    assert login["authenticated"] is True and login["role"] == "owner"
    assert login["idle_ttl"] == IDLE_TTL_SECONDS
    assert login["absolute_ttl"] == ABSOLUTE_TTL_SECONDS
    auth = {"Cookie": cookie.split(";")[0]}
    csrf = login["csrf_token"]
    st, raw, _ = _req(base, "GET", "/api/claims?format=list", headers=auth)
    assert st == 200 and IDENTIFIERS[0].encode() in raw
    st, raw, _ = _req(base, "GET", f"/api/claims/cghs/{saved_claim}",
                      headers=auth)
    assert st == 200 and IDENTIFIERS[1].encode() in raw
    # Cross-scheme isolation & sanitized 404 errors
    for route in (f"/api/claims/railway/{saved_claim}",
                  f"/api/claims/cghs/{'f' * 32}"):
        st, raw, _ = _req(base, "GET", route, headers=auth)
        assert st == 404
        assert b"/home/user" not in raw and b".json" not in raw
        assert b"SYN-SEC" not in raw
    # CSRF enforcement on state-changing route
    st, raw, _ = _req(base, "POST", "/api/settings", {"top": 12}, headers=auth)
    assert st == 403 and b"CSRF" in raw
    st, raw, _ = _req(base, "POST", "/api/settings", {"top": 12},
                      headers={**auth, CSRF_HEADER: "wrong-token"})
    assert st == 403
    st, raw, _ = _req(base, "POST", "/api/settings", {"top": 12},
                      headers={**auth, CSRF_HEADER: csrf})
    assert st == 200
    # Logout invalidates the session
    st, raw, _ = _req(base, "POST", "/api/auth/logout", {},
                      headers={**auth, CSRF_HEADER: csrf})
    assert st == 200 and json.loads(raw)["authenticated"] is False
    st, raw, _ = _req(base, "GET", "/api/claims?format=list", headers=auth)
    assert st == 401


def test_d_invalid_and_expired_sessions_rejected():
    clock = [1_000_000.0]
    auth = OwnerAuth(passphrase=TEST_OWNER_PASSPHRASE,
                     absolute_ttl=240, idle_ttl=60, clock=lambda: clock[0])
    srv = create_server(port=0, auth=auth)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        st, raw, hdrs = _req(base, "POST", "/api/auth/login",
                             {"passphrase": TEST_OWNER_PASSPHRASE})
        assert st == 200
        cookie = {"Cookie": hdrs["Set-Cookie"].split(";")[0]}
        csrf = json.loads(raw)["csrf_token"]
        st, _, _ = _req(base, "GET", "/api/claims?format=list", headers=cookie)
        assert st == 200
        st, _, _ = _req(base, "GET", "/api/claims?format=list",
                        headers={"Cookie": SESSION_COOKIE + "=invalid"})
        assert st == 401
        # Idle expiry (even with refreshed activity, absolute TTL terminates)
        clock[0] += 61
        st, _, _ = _req(base, "GET", "/api/claims?format=list", headers=cookie)
        assert st == 401
        # Fresh session, then cross absolute TTL with periodic requests
        clock[0] += 1
        st, raw, hdrs = _req(base, "POST", "/api/auth/login",
                             {"passphrase": TEST_OWNER_PASSPHRASE})
        assert st == 200
        cookie = {"Cookie": hdrs["Set-Cookie"].split(";")[0]}
        csrf = json.loads(raw)["csrf_token"]
        for _ in range(3):
            clock[0] += 50
            assert _req(base, "GET", "/api/claims?format=list",
                        headers=cookie)[0] == 200
        clock[0] += 100  # > 240 s absolute lifetime from login
        st, raw, _ = _req(base, "GET", "/api/claims?format=list",
                          headers=cookie)
        assert st == 401 and json.loads(raw).get("auth_required") is True
        st, _, _ = _req(base, "POST", "/api/settings", {"top": 10},
                        headers={**cookie, CSRF_HEADER: csrf})
        assert st == 401
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


# 3 — HTML / extracted-content safety contract ----------------------------
def test_e_html_escape_contract_and_vendor_notices():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "const e=v=>String(v??'').replace(" in html and "charCodeAt(0)" in html
    assert "cdnjs.cloudflare.com" not in html
    assert 'src="/static/vendor/pdfjs/pdf.min.js"' in html
    assert "'/static/vendor/pdfjs/pdf.worker.min.js'" in html
    assert "https://" not in html and "http://" not in html
    expected = {
        "pdf.min.js": "5b5799e6f8c680663207ac5b42ee14eed2a406fa7af48f50c154f0c0b1566946",
        "pdf.worker.min.js": "feabdf309770ed24bba31a5467836cdc8cf639c705af27d52b585b041bb8527b",
    }
    for name, digest in expected.items():
        assert hashlib.sha256((VENDOR / name).read_bytes()).hexdigest() == digest
    license_text = (VENDOR / "LICENSE").read_text(encoding="utf-8")
    assert "Apache License" in license_text and "Version 2.0" in license_text
    notice = (VENDOR / "NOTICE.md").read_text(encoding="utf-8")
    assert "pdfjs-dist@3.11.174" in notice and "Apache-2.0" in notice


def test_f_local_service_and_no_hardcoded_production_credentials(secure_env, saved_claim):
    """Loopback-only bind, encrypted at rest, no hardcoded usable secret."""
    from app.server import DEFAULT_HOST, _startup_message
    assert DEFAULT_HOST == "127.0.0.1"
    _, srv = secure_env
    assert "local only" in _startup_message(srv)
    auth_src = (ROOT / "app" / "auth.py").read_text(encoding="utf-8")
    assert "secrets.token_urlsafe" in auth_src
    assert "GOVCLAIM_OWNER_PASSPHRASE" in auth_src
    # Saved claim is encrypted at rest; no PDF files written into the repo.
    claim_file = CLAIMS_DIR / "cghs" / f"{saved_claim}.json"
    assert claim_file.is_file()
    raw = claim_file.read_bytes()
    assert b"__gcs_enc" in raw and b"A256GCM" in raw
    for token in IDENTIFIERS:
        assert token.encode() not in raw
    assert not [p for p in ROOT.rglob("*.pdf")
                if p.is_file() and p.read_bytes()[:5] == b"%PDF-"]
