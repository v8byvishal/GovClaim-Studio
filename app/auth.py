"""Local Owner/Admin session authentication and CSRF protection.

GovClaim Studio is a single-computer, loopback-only application. Saved claims
contain patient identifiers, so every route that reads or mutates stored claim
data requires an authenticated Owner/Admin session.

No usable credential or encryption key is hard-coded here:

* ``GOVCLAIM_OWNER_PASSPHRASE`` may provide the owner passphrase.
* Otherwise a random ephemeral passphrase is generated in memory on server
  start and printed once to the local console (never written to disk).

Sessions live in memory only, are bound to an ``HttpOnly; SameSite=Strict``
cookie, expire after a fixed absolute and idle TTL, and are paired with a
per-session CSRF token required on state-changing requests via
``X-GCS-CSRF``.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from typing import Optional

SESSION_COOKIE = "gcs_owner_session"
CSRF_HEADER = "X-GCS-CSRF"
ROLE_OWNER = "owner"

ABSOLUTE_TTL_SECONDS = 8 * 60 * 60
IDLE_TTL_SECONDS = 30 * 60
MAX_FAILED_LOGINS = 8
LOGIN_WINDOW_SECONDS = 60
MIN_PASSPHRASE_LENGTH = 8

# Common placeholder/credential-stuffing passphrases are rejected when
# supplied through GOVCLAIM_OWNER_PASSPHRASE.
WEAK_PASSPHRASES = frozenset({
    "password", "password1", "password123", "admin", "admin123", "admin@123",
    "12345678", "123456789", "changeme", "default", "letmein", "qwerty",
    "qwerty123", "owner", "secret", "test1234", "govclaim",
    "govclaimstudio", "passw0rd",
})

_COOKIE_VALUE_RE = re.compile(r"^[A-Za-z0-9_\-]+$")


def parse_cookie(cookie_header: Optional[str], name: str) -> Optional[str]:
    """Return one cookie value without exposing others."""
    if not cookie_header:
        return None
    for part in cookie_header.split(";"):
        key, sep, value = part.strip().partition("=")
        if sep and key == name:
            value = value.strip()
            return value if _COOKIE_VALUE_RE.fullmatch(value) else None
    return None


class OwnerAuth:
    """In-memory Owner/Admin session manager (one manager per server process)."""

    def __init__(self, passphrase: Optional[str] = None, *,
                 absolute_ttl: int = ABSOLUTE_TTL_SECONDS,
                 idle_ttl: int = IDLE_TTL_SECONDS,
                 clock=None):
        self._clock = clock or time.monotonic
        self.absolute_ttl = int(absolute_ttl)
        self.idle_ttl = int(idle_ttl)
        self.generated_passphrase: Optional[str] = None
        if passphrase is None:
            passphrase = os.environ.get("GOVCLAIM_OWNER_PASSPHRASE")
        if not passphrase:
            passphrase = secrets.token_urlsafe(24)
            self.generated_passphrase = passphrase
        if len(passphrase) < MIN_PASSPHRASE_LENGTH:
            raise ValueError(
                f"owner passphrase must be at least {MIN_PASSPHRASE_LENGTH} characters")
        if passphrase.strip().lower() in WEAK_PASSPHRASES:
            raise ValueError("owner passphrase is too weak or default-looking")
        self._salt = secrets.token_bytes(16)
        self._digest = hashlib.pbkdf2_hmac(
            "sha256", passphrase.encode("utf-8"), self._salt, 120_000)
        self._sessions: dict[str, dict] = {}
        self._failures: list[float] = []
        self._lock = threading.Lock()

    def login(self, passphrase: str) -> Optional[dict]:
        """Verify the owner passphrase and issue a new session + CSRF token."""
        now = self._clock()
        with self._lock:
            self._failures = [t for t in self._failures
                              if now - t < LOGIN_WINDOW_SECONDS]
            if len(self._failures) >= MAX_FAILED_LOGINS:
                return None
            candidate = (passphrase or "").encode("utf-8")
            digest = hashlib.pbkdf2_hmac(
                "sha256", candidate, self._salt, 120_000)
            if not hmac.compare_digest(digest, self._digest):
                self._failures.append(now)
                return None
            self._failures.clear()
            self._prune(now)
            sid = secrets.token_urlsafe(32)
            csrf = secrets.token_urlsafe(32)
            self._sessions[sid] = {
                "sid": sid,
                "csrf": csrf,
                "role": ROLE_OWNER,
                "created": now,
                "last_seen": now,
                "expires": now + self.absolute_ttl,
            }
            return dict(self._sessions[sid])

    def authenticate(self, cookie_header: Optional[str]) -> Optional[dict]:
        """Return the live session for a valid cookie, or None (expired/invalid)."""
        sid = parse_cookie(cookie_header, SESSION_COOKIE)
        if not sid:
            return None
        now = self._clock()
        with self._lock:
            self._prune(now)
            session = self._sessions.get(sid)
            if session is None:
                return None
            # Refresh only the idle window; absolute expiry never extends.
            session["last_seen"] = now
            return dict(session)

    def verify_csrf(self, session: Optional[dict], token: Optional[str]) -> bool:
        """Constant-time comparison of the session-bound CSRF token."""
        if not session or not token:
            return False
        expected = session.get("csrf") or ""
        return (len(token) <= 256 and
                hmac.compare_digest(token.encode("utf-8"),
                                    expected.encode("utf-8")))

    def logout(self, session: Optional[dict]) -> None:
        if not session:
            return
        with self._lock:
            self._sessions.pop(session.get("sid"), None)

    def active_count(self) -> int:
        with self._lock:
            self._prune(self._clock())
            return len(self._sessions)

    def _prune(self, now: float) -> None:
        expired = [sid for sid, s in self._sessions.items()
                   if now >= s["expires"] or now - s["last_seen"] >= self.idle_ttl]
        for sid in expired:
            self._sessions.pop(sid, None)


__all__ = ["OwnerAuth", "SESSION_COOKIE", "CSRF_HEADER", "ROLE_OWNER",
           "parse_cookie", "ABSOLUTE_TTL_SECONDS", "IDLE_TTL_SECONDS"]
