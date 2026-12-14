"""AES-256-GCM encryption for claim records at rest.

Scope
-----
Saved claim JSON documents contain patient data, so every record written by
:class:`app.storage.ClaimStore` is sealed with AES-256-GCM (authenticated
encryption): a random 96-bit nonce per record, and the scheme + claim ID
bound into the record as additional authenticated data (AAD) so a ciphertext
cannot be moved between schemes or claim files without detection.

Key management (transparent, no administrator rights, no PowerShell)
--------------------------------------------------------------------
* **Windows (production target):** a random 256-bit key is generated on
  first use and immediately protected with **Windows DPAPI, CurrentUser
  scope**, through the documented ctypes calls to ``CryptProtectData`` /
  ``CryptUnprotectData`` (``CRYPTPROTECT_UI_FORBIDDEN`` — no UI, no
  elevation). The protected blob is stored at::

      %LOCALAPPDATA%\\GovClaimStudio\\claim_key.bin

  i.e. in the current user's local application-data directory —
  **outside** the project, **outside** the executable folder and outside
  the claims directory. DPAPI ties the blob to the logged-in Windows
  user; only that user can unprotect it. No plaintext key is ever
  written next to the encrypted claim files.

* **Non-Windows (development):** the key file lives under
  ``$XDG_CONFIG_HOME/govclaim-studio/claim_key.bin`` (default
  ``~/.config/govclaim-studio/``) with ``0600`` permissions — still outside
  the project and outside the claims directory.

* **Tests:** an explicit key is injected with :func:`set_key` (or the
  ``key=`` argument of ``ClaimStore``). Production key protection is never
  weakened to simplify tests.

The envelope written next to each claim::

    {"__gcs_enc": 1, "alg": "A256GCM", "scheme": "...", "claim_id": "...",
     "nonce": "<base64>", "ct": "<base64 ciphertext+tag>"}
"""
from __future__ import annotations

import base64
import ctypes
import os
import secrets
import sys
from pathlib import Path
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

__all__ = [
    "ClaimCipherError", "seal_record", "open_record",
    "set_key", "get_key", "key_file_path",
]

KEY_LEN = 32           # AES-256
NONCE_LEN = 12         # 96-bit GCM nonce (unique random per record)
_ENVELOPE_VERSION = 1
_AAD_PREFIX = b"gcs.claim.v1"

# Explicitly injected key (tests / advanced embedding). None = production path.
_injected_key: Optional[bytes] = None


class ClaimCipherError(Exception):
    """Authenticated decryption failed: wrong key, tampering, or bad metadata."""


def set_key(key: Optional[bytes]) -> None:
    """Inject an explicit 256-bit key (used by tests). None resets."""
    global _injected_key
    if key is not None:
        if not isinstance(key, (bytes, bytearray)) or len(key) != KEY_LEN:
            raise ValueError(f"key must be exactly {KEY_LEN} bytes")
        key = bytes(key)
    _injected_key = key


def key_file_path() -> Path:
    """Location of the protected key file — always outside the project
    and outside the claim files (Phase 10: ``%LOCALAPPDATA%\\
    GovClaimStudio\\claim_key.bin`` on Windows)."""
    if sys.platform == "win32":
        from .paths import user_data_dir
        return user_data_dir() / "claim_key.bin"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "govclaim-studio" / "claim_key.bin"


# --------------------------------------------------------------------------
# Windows DPAPI (CurrentUser) — documented, transparent ctypes implementation.
# No PowerShell, no ExecutionPolicy changes, no elevation, no hidden scripts.
# --------------------------------------------------------------------------
class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint),
                ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_protect(data: bytes, description: str) -> bytes:
    """Seal `data` for the current Windows user (CryptProtectData)."""
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    buf = ctypes.create_string_buffer(data, len(data))
    in_blob = _DATA_BLOB(len(data),
                         ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    if not crypt32.CryptProtectData(
            ctypes.byref(in_blob), description.encode("utf-8"), None,
            None, None, 0x1,  # CRYPTPROTECT_UI_FORBIDDEN — never show UI
            ctypes.byref(out_blob)):
        raise OSError(ctypes.get_last_error(), "CryptProtectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(blob: bytes) -> bytes:
    """Unseal a CurrentUser DPAPI blob (only the same Windows user can)."""
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    buf = ctypes.create_string_buffer(blob, len(blob))
    in_blob = _DATA_BLOB(len(blob),
                         ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(
            ctypes.byref(in_blob), None, None, None, None, 0x1,
            ctypes.byref(out_blob)):
        raise OSError(ctypes.get_last_error(), "CryptUnprotectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def get_key() -> bytes:
    """Return the 256-bit record key (injected, or loaded/created on disk)."""
    if _injected_key is not None:
        return _injected_key
    path = key_file_path()
    if path.exists():
        blob = path.read_bytes()
        if len(blob) == KEY_LEN and sys.platform != "win32":
            return blob                       # dev file already raw key
        if sys.platform == "win32":
            return _dpapi_unprotect(blob)     # DPAPI-protected blob
        raise ClaimCipherError(
            f"unexpected key file format at {path} — refusing to use it")
    return _create_key_file(path)


def _create_key_file(path: Path) -> bytes:
    """Generate a fresh key and persist it protected for this platform."""
    key = secrets.token_bytes(KEY_LEN)
    path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        blob = _dpapi_protect(key, "GovClaim Studio claim encryption key")
        path.write_bytes(blob)                # DPAPI ciphertext, not the key
    else:
        # Dev-only fallback: exclusive-create with 0600, outside the project.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(key)
    return key


# --------------------------------------------------------------------------
# Record envelope
# --------------------------------------------------------------------------
def _aad(scheme: str, claim_id: str) -> bytes:
    """Authenticated metadata binding: record -> (scheme, claim_id)."""
    return b"|".join([_AAD_PREFIX, scheme.encode("utf-8"),
                      claim_id.encode("utf-8")])


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def seal_record(scheme: str, claim_id: str, plaintext: bytes,
                key: Optional[bytes] = None) -> dict:
    """Encrypt one claim document into its storage envelope."""
    key = key or get_key()
    nonce = secrets.token_bytes(NONCE_LEN)
    ct = AESGCM(key).encrypt(nonce, plaintext, _aad(scheme, claim_id))
    return {
        "__gcs_enc": _ENVELOPE_VERSION,
        "alg": "A256GCM",
        "scheme": scheme,
        "claim_id": claim_id,
        "nonce": _b64(nonce),
        "ct": _b64(ct),                       # AESGCM appends the 16-byte tag
    }


def open_record(scheme: str, claim_id: str, envelope: dict,
                key: Optional[bytes] = None) -> bytes:
    """Decrypt and authenticate one claim record.

    Raises ClaimCipherError on tampering, wrong key, or metadata that does
    not match the scheme/claim ID it is filed under.
    """
    if not isinstance(envelope, dict) or envelope.get("__gcs_enc") != 1:
        raise ClaimCipherError("not an encrypted claim record")
    if envelope.get("alg") != "A256GCM":
        raise ClaimCipherError(
            f"unsupported algorithm: {envelope.get('alg')!r}")
    if envelope.get("scheme") != scheme or envelope.get("claim_id") != claim_id:
        raise ClaimCipherError(
            "encrypted record metadata does not match its scheme/claim id")
    try:
        nonce = _unb64(envelope["nonce"])
        ct = _unb64(envelope["ct"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ClaimCipherError(f"malformed envelope: {exc}") from exc
    key = key or get_key()
    try:
        return AESGCM(key).decrypt(nonce, ct, _aad(scheme, claim_id))
    except InvalidTag as exc:
        raise ClaimCipherError(
            "authentication failed — wrong key or tampered record") from exc
