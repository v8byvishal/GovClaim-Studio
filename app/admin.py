"""Phase 9.5 — owner Admin Mode (private PIN, session-only).

Section A of the Phase 9.5 spec: master rate editing stays LOCKED in
normal mode. The operator must explicitly enable Admin Mode with a
private owner-created PIN before any master rate override can be added,
edited, approved or revoked.

Hard security rules:

* NO default PIN exists anywhere — no ``2580``, no fallback, no
  hardcoded constant. The first PIN is created by the owner through
  ``POST /api/admin/setup`` and that endpoint refuses to run twice.
* Only a PBKDF2-HMAC-SHA256 hash (per-file random salt, iterations
  stored with the hash) is persisted. The PIN itself is never written to
  disk, never logged, never returned by any API.
* Admin Mode is SESSION-ONLY: an in-memory token map dies with the
  process, so locking the application or restarting it always disables
  Admin Mode. Sessions also auto-lock after inactivity
  (``GOVCLAIM_ADMIN_TIMEOUT`` seconds, default 900).
* PIN verification and token comparison are constant-time.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

__all__ = [
    "AdminError", "AdminAuthError", "AdminModeRequiredError",
    "pin_file", "pin_is_set", "setup_pin", "verify_pin", "change_pin",
    "enable_session", "session_active", "lock_session", "reset_sessions",
    "timeout_seconds", "session_count",
]

DEFAULT_TIMEOUT = 900          # seconds of inactivity before auto-lock
PBKDF2_ITERATIONS = 200_000    # stored alongside each hash


class AdminError(ValueError):
    """Invalid Admin Mode payload or state transition."""


class AdminAuthError(AdminError):
    """PIN verification failed (or no PIN is set up yet)."""


class AdminModeRequiredError(AdminError):
    """A rate-editing action was attempted without an active session."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def pin_file() -> Path:
    """Path of the PIN hash file (env override for isolated tests)."""
    env = os.environ.get("GOVCLAIM_ADMIN_PATH")
    if env:
        return Path(env)
    from .paths import is_frozen, resource_root, user_data_dir
    if is_frozen():
        return user_data_dir() / "admin_pin.json"
    return resource_root() / "data" / "admin_pin.json"


def _read_pin_record() -> Optional[dict]:
    try:
        data = json.loads(pin_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("hash") else None


def _iterations() -> int:
    raw = os.environ.get("GOVCLAIM_ADMIN_PBKDF2_ITERS")
    if raw:
        try:
            return max(1_000, int(raw))
        except ValueError:
            pass
    return PBKDF2_ITERATIONS


def _hash_pin(pin: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt,
                               iterations)


def _validate_new_pin(pin, confirm) -> str:
    if not isinstance(pin, str) or not pin:
        raise AdminError("PIN is required")
    if not (pin.isdigit() and 4 <= len(pin) <= 12):
        raise AdminError(
            "PIN must be 4–12 digits (create your own private PIN — "
            "no default PIN is provided)")
    if confirm is not None and pin != confirm:
        raise AdminError("PIN confirmation does not match")
    return pin


def pin_is_set() -> bool:
    return _read_pin_record() is not None


def setup_pin(pin, confirm=None) -> dict:
    """First-time owner PIN creation. Fails loudly if one already
    exists — the PIN can only be CHANGED afterwards, never re-seeded."""
    if pin_is_set():
        raise AdminError(
            "Admin PIN already set — use PIN change instead "
            "(no default PIN exists and it cannot be overwritten)")
    clean = _validate_new_pin(pin, confirm)
    salt = secrets.token_bytes(16)
    iterations = _iterations()
    digest = _hash_pin(clean, salt, iterations)
    record = {
        "version": 1,
        "algo": "PBKDF2-HMAC-SHA256",
        "iterations": iterations,
        "salt": base64.b64encode(salt).decode("ascii"),
        "hash": base64.b64encode(digest).decode("ascii"),
        "created_at": _now(),
        "updated_at": _now(),
    }
    path = pin_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return {"pin_set": True, "created_at": record["created_at"]}


def verify_pin(pin) -> bool:
    """Constant-time PIN check. False when no PIN exists or it is wrong.
    The stored record only ever contains the salted hash."""
    record = _read_pin_record()
    if record is None or not isinstance(pin, str) or not pin:
        return False
    try:
        salt = base64.b64decode(record["salt"])
        expected = base64.b64decode(record["hash"])
        iterations = int(record.get("iterations") or PBKDF2_ITERATIONS)
    except (ValueError, TypeError, KeyError):
        return False
    actual = _hash_pin(pin, salt, iterations)
    return hmac.compare_digest(actual, expected)


def change_pin(current_pin, new_pin, confirm_new=None) -> dict:
    """Change the owner PIN. Requires the CURRENT PIN (knowledge check)
    and an exact confirmation of the new one. Only the new hash is
    stored; the previous hash is replaced, never kept."""
    if not pin_is_set():
        raise AdminError("no Admin PIN is set — run setup first")
    if not verify_pin(current_pin):
        raise AdminAuthError("current PIN is incorrect")
    clean = _validate_new_pin(new_pin, confirm_new)
    salt = secrets.token_bytes(16)
    iterations = _iterations()
    digest = _hash_pin(clean, salt, iterations)
    path = pin_file()
    try:
        record = _read_pin_record() or {}
    except Exception:                                    # pragma: no cover
        record = {}
    record.update({
        "iterations": iterations,
        "salt": base64.b64encode(salt).decode("ascii"),
        "hash": base64.b64encode(digest).decode("ascii"),
        "updated_at": _now(),
    })
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    # Changing the PIN invalidates every existing session — the operator
    # re-enables Admin Mode with the new PIN.
    reset_sessions()
    return {"changed": True, "updated_at": record["updated_at"]}


# ---------------------------------------------------------------------------
# session-only Admin Mode (in-memory; never persisted)
# ---------------------------------------------------------------------------
_SESSIONS: dict[str, float] = {}     # token -> last activity (monotonic)


def timeout_seconds() -> float:
    raw = os.environ.get("GOVCLAIM_ADMIN_TIMEOUT")
    if raw:
        try:
            value = float(raw)
            if value >= 0:
                return value
        except ValueError:
            pass
    return float(DEFAULT_TIMEOUT)


def enable_session(pin) -> dict:
    """Verify the PIN and start a session-only Admin Mode token."""
    if not pin_is_set():
        raise AdminError("no Admin PIN is set — run setup first")
    if not verify_pin(pin):
        raise AdminAuthError("PIN is incorrect")
    token = secrets.token_urlsafe(32)
    _SESSIONS[token] = time.monotonic()
    return {"token": token, "timeout_seconds": timeout_seconds(),
            "admin_active": True}


def session_active(token: Optional[str]) -> bool:
    """True while the token exists and its inactivity window has not
    expired. Successful checks refresh the inactivity clock."""
    if not token or token not in _SESSIONS:
        return False
    idle = time.monotonic() - _SESSIONS[token]
    if idle > timeout_seconds():
        _SESSIONS.pop(token, None)
        return False
    _SESSIONS[token] = time.monotonic()
    return True


def lock_session(token: Optional[str]) -> bool:
    """Explicit lock (also used by 'lock the app')."""
    if token and token in _SESSIONS:
        _SESSIONS.pop(token, None)
        return True
    return False


def reset_sessions() -> None:
    """Drop every session (restart semantics / test isolation)."""
    _SESSIONS.clear()


def session_count() -> int:
    return len(_SESSIONS)
