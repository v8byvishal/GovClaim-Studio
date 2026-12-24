"""Shared Owner/Admin test authentication helper (synthetic passphrase only).

Existing tests obtain a real owner session through the live
``POST /api/auth/login`` endpoint and send the resulting ``Cookie`` and
``X-GCS-CSRF`` headers. No authentication bypass is installed in the server.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from app.auth import CSRF_HEADER, SESSION_COOKIE
from app.server import AppContext, OwnerAuth, create_server

TEST_OWNER_PASSPHRASE = "SYNTHETIC-TEST-OWNER-ONLY-NOT-A-REAL-CREDENTIAL"


def make_test_auth() -> OwnerAuth:
    """An OwnerAuth instance with a synthetic test-only passphrase."""
    return OwnerAuth(passphrase=TEST_OWNER_PASSPHRASE)


def make_test_context(*args, **kwargs) -> AppContext:
    """AppContext whose owner passphrase is known to synthetic test clients."""
    kwargs.setdefault("auth", make_test_auth())
    return AppContext(*args, **kwargs)


def make_test_server(*args, **kwargs):
    """create_server() with a known synthetic owner passphrase."""
    kwargs.setdefault("auth", make_test_auth())
    return create_server(*args, **kwargs)


def login_headers(base_url: str,
                  passphrase: str = TEST_OWNER_PASSPHRASE) -> dict[str, str]:
    """Perform a real login over HTTP and return Cookie + CSRF headers."""
    req = urllib.request.Request(
        base_url.rstrip("/") + "/api/auth/login",
        data=json.dumps({"passphrase": passphrase}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        assert resp.status == 200
        body = json.loads(resp.read())
        cookie = resp.headers.get("Set-Cookie", "").split(";")[0]
    assert cookie.startswith(SESSION_COOKIE + "=")
    return {"Cookie": cookie, CSRF_HEADER: body["csrf_token"]}


_HEADERS_CACHE: dict[str, dict[str, str]] = {}


def auth_headers(base_url: str) -> dict[str, str]:
    """Cached real-login headers for a test server base URL."""
    key = base_url.rstrip("/")
    if key not in _HEADERS_CACHE:
        _HEADERS_CACHE[key] = login_headers(key)
    return dict(_HEADERS_CACHE[key])
