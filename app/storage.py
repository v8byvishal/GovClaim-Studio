"""Encrypted local JSON storage for claim drafts (scheme-separated).

Each claim is stored as one **AES-256-GCM encrypted** JSON envelope under
data/claims/<scheme>/<claim_id>.json (see app.crypto for key management).
Filenames contain only the random claim id — never patient identifiers —
and the CGHS/Railway directory separation is preserved.

Legacy records written before Phase 2.1 as plaintext JSON are still
readable; the next save re-encrypts them. New saves are always encrypted.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from .crypto import ClaimCipherError, open_record, seal_record
from .models import CGHSClaim, ClaimDocument, RailwayClaim, SCHEMES
from .paths import claims_dir

ROOT = Path(__file__).resolve().parent.parent
# Development: repository data/claims (identical to Phases 1-9).
# Frozen build (Windows portable): %LOCALAPPDATA%\GovClaimStudio\claims
# so application updates never touch stored claims (Phase 10).
CLAIMS_DIR = claims_dir()

__all__ = ["ClaimStore", "CLAIMS_DIR", "ClaimCipherError"]

_SAFE_ID = re.compile(r"^[a-f0-9]{6,32}$")


def _claim_class(scheme: str):
    if scheme == "cghs":
        return CGHSClaim
    if scheme == "railway":
        return RailwayClaim
    raise ValueError(f"unknown scheme: {scheme!r}")


class ClaimStore:
    """Read/write encrypted claim drafts, one directory per scheme."""

    def __init__(self, base_dir: Path = CLAIMS_DIR,
                 key: Optional[bytes] = None):
        """`key` optionally injects an explicit 256-bit AES key (tests);
        production resolves the platform-protected key via app.crypto."""
        self.base_dir = Path(base_dir)
        self._key = key
        for scheme in SCHEMES:
            (self.base_dir / scheme).mkdir(parents=True, exist_ok=True)

    def _path(self, scheme: str, claim_id: str) -> Path:
        if scheme not in SCHEMES:
            raise ValueError(f"unknown scheme: {scheme!r}")
        if not _SAFE_ID.match(claim_id or ""):
            raise ValueError(f"invalid claim id: {claim_id!r}")
        return self.base_dir / scheme / f"{claim_id}.json"

    def save(self, claim: ClaimDocument) -> Path:
        """Persist an encrypted claim under its own scheme namespace."""
        if claim.scheme not in SCHEMES:
            raise ValueError(f"unknown scheme: {claim.scheme!r}")
        expected = _claim_class(claim.scheme)
        if type(claim) is not expected:
            raise ValueError(
                f"claim class {type(claim).__name__} does not match scheme {claim.scheme!r}"
            )
        claim.touch()
        path = self._path(claim.scheme, claim.claim_id)
        plaintext = json.dumps(claim.to_dict(), ensure_ascii=False).encode("utf-8")
        envelope = seal_record(claim.scheme, claim.claim_id, plaintext,
                               key=self._key)
        path.write_text(json.dumps(envelope, indent=2, ensure_ascii=False),
                        encoding="utf-8")
        return path

    def load(self, scheme: str, claim_id: str) -> ClaimDocument:
        path = self._path(scheme, claim_id)
        if not path.exists():
            raise FileNotFoundError(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("__gcs_enc") == 1:
            plaintext = open_record(scheme, claim_id, data, key=self._key)
            data = json.loads(plaintext.decode("utf-8"))
        # else: legacy plaintext record from before Phase 2.1 (re-saved
        # encrypted on the next write)
        if data.get("scheme") != scheme:
            raise ValueError(
                f"claim {claim_id} stored under scheme {data.get('scheme')!r}, "
                f"requested {scheme!r}"
            )
        return _claim_class(scheme).from_dict(data)

    def list(self, scheme: str) -> list:
        """List saved claims for one scheme (newest first)."""
        if scheme not in SCHEMES:
            raise ValueError(f"unknown scheme: {scheme!r}")
        out = []
        for path in sorted((self.base_dir / scheme).glob("*.json")):
            claim_id = path.stem
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("__gcs_enc") == 1:
                    plaintext = open_record(scheme, claim_id, data,
                                            key=self._key)
                    data = json.loads(plaintext.decode("utf-8"))
            except ClaimCipherError:
                # visible but opaque: never leak ciphertext contents
                out.append({"claim_id": claim_id, "scheme": scheme,
                            "title": "(unreadable — wrong key or tampered)",
                            "status": "unreadable", "bill_number": "",
                            "patient_name": "", "updated_at": ""})
                continue
            except (OSError, json.JSONDecodeError, ValueError):
                continue
            out.append({
                "claim_id": data.get("claim_id", claim_id),
                "scheme": data.get("scheme", scheme),
                "title": data.get("title", ""),
                "status": data.get("status", "draft"),
                "bill_number": data.get("bill", {}).get("bill_number", ""),
                "patient_name": data.get("patient", {}).get("patient_name", ""),
                "updated_at": data.get("updated_at", ""),
            })
        out.sort(key=lambda d: d.get("updated_at", ""), reverse=True)
        return out

    def delete(self, scheme: str, claim_id: str) -> None:
        path = self._path(scheme, claim_id)
        if path.exists():
            path.unlink()
