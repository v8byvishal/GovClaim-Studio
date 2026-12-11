"""Local JSON storage for claim drafts (scheme-separated directories).

Simple file-based persistence for the desktop workflow — no database,
no cloud, no authentication. Each claim is stored as one JSON document
under data/claims/<scheme>/<claim_id>.json.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .models import CGHSClaim, ClaimDocument, RailwayClaim, SCHEMES

ROOT = Path(__file__).resolve().parent.parent
CLAIMS_DIR = ROOT / "data" / "claims"

__all__ = ["ClaimStore", "CLAIMS_DIR"]

_SAFE_ID = re.compile(r"^[a-f0-9]{6,32}$")


def _claim_class(scheme: str):
    if scheme == "cghs":
        return CGHSClaim
    if scheme == "railway":
        return RailwayClaim
    raise ValueError(f"unknown scheme: {scheme!r}")


class ClaimStore:
    """Read/write claim drafts as JSON files, one directory per scheme."""

    def __init__(self, base_dir: Path = CLAIMS_DIR):
        self.base_dir = Path(base_dir)
        for scheme in SCHEMES:
            (self.base_dir / scheme).mkdir(parents=True, exist_ok=True)

    def _path(self, scheme: str, claim_id: str) -> Path:
        if scheme not in SCHEMES:
            raise ValueError(f"unknown scheme: {scheme!r}")
        if not _SAFE_ID.match(claim_id or ""):
            raise ValueError(f"invalid claim id: {claim_id!r}")
        return self.base_dir / scheme / f"{claim_id}.json"

    def save(self, claim: ClaimDocument) -> Path:
        """Persist a claim under its own scheme namespace."""
        if claim.scheme not in SCHEMES:
            raise ValueError(f"unknown scheme: {claim.scheme!r}")
        expected = _claim_class(claim.scheme)
        if type(claim) is not expected:
            raise ValueError(
                f"claim class {type(claim).__name__} does not match scheme {claim.scheme!r}"
            )
        claim.touch()
        path = self._path(claim.scheme, claim.claim_id)
        path.write_text(
            json.dumps(claim.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return path

    def load(self, scheme: str, claim_id: str) -> ClaimDocument:
        path = self._path(scheme, claim_id)
        if not path.exists():
            raise FileNotFoundError(path)
        data = json.loads(path.read_text(encoding="utf-8"))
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
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            out.append({
                "claim_id": data.get("claim_id", path.stem),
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
