"""Rate catalogue handling — strictly scheme-separated.

CGHS:   loader for the imported 1,998-record Semi-Private catalogue.
        All three printed rate columns (Non-NABH, NABH, Super Speciality)
        are preserved. NO base column is selected and NO ward multiplier is
        applied until the user explicitly confirms the base column.
Railway: empty store, status "pending_catalogue". CGHS data can never be
        loaded into it.
"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from .models import RateCatalogueRecord

ROOT = Path(__file__).resolve().parent.parent
CGHS_CATALOGUE_JSON = ROOT / "data" / "catalogue" / "cghs_rates.json"

EXPECTED_CGHS_RECORDS = 1998
RATE_COLUMNS = ("rate_non_nabh", "rate_nabh", "rate_super_speciality")

__all__ = [
    "CGHSRateCatalogue",
    "RailwayRateCatalogue",
    "RateCatalogueError",
    "CGHS_CATALOGUE_JSON",
    "EXPECTED_CGHS_RECORDS",
    "RATE_COLUMNS",
]


class RateCatalogueError(RuntimeError):
    """Raised when a catalogue fails validation or a scheme boundary is hit."""


class CGHSRateCatalogue:
    """Read-only view over the imported CGHS catalogue records."""

    scheme = "cghs"

    def __init__(self, records: list, source_file: str):
        self._records = list(records)
        self.source_file = source_file
        self._validate()

    @classmethod
    def load(cls, path: Path = CGHS_CATALOGUE_JSON) -> "CGHSRateCatalogue":
        if not path.exists():
            raise RateCatalogueError(
                f"CGHS catalogue not found: {path}. "
                "Run tools/import_cghs_catalogue.py first."
            )
        payload = json.loads(path.read_text(encoding="utf-8"))
        records = [RateCatalogueRecord(scheme="cghs", **row) for row in payload["records"]]
        return cls(records, payload.get("source_file", ""))

    def _validate(self) -> None:
        if len(self._records) != EXPECTED_CGHS_RECORDS:
            raise RateCatalogueError(
                f"CGHS catalogue must contain {EXPECTED_CGHS_RECORDS} records, "
                f"found {len(self._records)}"
            )
        codes = [r.code for r in self._records]
        if len(set(codes)) != len(codes):
            raise RateCatalogueError("CGHS catalogue contains duplicate codes")
        srs = [r.sr for r in self._records]
        if srs != list(range(1, EXPECTED_CGHS_RECORDS + 1)):
            raise RateCatalogueError("CGHS catalogue Sr. No sequence is not 1..1998")
        for r in self._records:
            if not r.code or not r.description or not r.speciality:
                raise RateCatalogueError(f"record {r.sr} has empty mandatory text")
            # all three rate columns must be present and numeric
            for col in RATE_COLUMNS:
                raw = getattr(r, f"{col}_raw")
                if not raw:
                    raise RateCatalogueError(f"record {r.sr} missing {col}")
                Decimal(raw)  # raises InvalidOperation on non-numeric
            if not r.source_file:
                raise RateCatalogueError(f"record {r.sr} missing provenance")

    def __len__(self) -> int:
        return len(self._records)

    def __iter__(self):
        return iter(self._records)

    @property
    def base_rate_column(self):
        """Not selected yet — must be confirmed by the user (Phase 1 rule)."""
        return None

    @property
    def status(self) -> dict:
        return {
            "scheme": "cghs",
            "status": "imported",
            "count": len(self._records),
            "columns": list(RATE_COLUMNS),
            "base_rate_column": self.base_rate_column,
            "ward_multiplier_applied": False,
            "source_file": self.source_file,
        }

    def get(self, code: str) -> RateCatalogueRecord:
        for r in self._records:
            if r.code == code:
                return r
        raise KeyError(code)


class RailwayRateCatalogue:
    """Railway rate store — intentionally empty until a real Railway
    catalogue is supplied. Importing CGHS data here is forbidden."""

    scheme = "railway"

    def __init__(self):
        self._records: list = []
        self.source_file = ""
        self.status_code = "pending_catalogue"

    @classmethod
    def load(cls, path: Path) -> "RailwayRateCatalogue":
        """Load a future Railway catalogue file. Refuses CGHS-sourced data."""
        if not path.exists():
            raise RateCatalogueError(f"Railway catalogue not found: {path}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("scheme") != "railway":
            raise RateCatalogueError(
                "Refusing to load: catalogue is not marked as scheme='railway' "
                "(CGHS rates must never enter the Railway store)"
            )
        store = cls()
        store._records = payload.get("records", [])
        store.source_file = payload.get("source_file", str(path))
        store.status_code = "imported"
        return store

    def import_records(self, records: list, source_file: str) -> None:
        """Explicit import path — also guarded against CGHS records."""
        for r in records:
            scheme = getattr(r, "scheme", None) or (r.get("scheme") if isinstance(r, dict) else None)
            if scheme != "railway":
                raise RateCatalogueError(
                    "Refusing import: record is not scheme='railway'"
                )
        self._records = list(records)
        self.source_file = source_file
        self.status_code = "imported"

    def __len__(self) -> int:
        return len(self._records)

    @property
    def status(self) -> dict:
        return {
            "scheme": "railway",
            "status": self.status_code,
            "count": len(self._records),
            "columns": [],
            "base_rate_column": None,
            "ward_multiplier_applied": False,
            "source_file": self.source_file,
            "note": "Railway rate catalogue not supplied yet — import pending.",
        }
