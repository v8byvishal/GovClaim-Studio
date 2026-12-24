"""Rate catalogue handling — strictly scheme-separated.

CGHS:   read-only loader for the 2,594-record master catalogue imported
        from the three ward XLSX workbooks (General, Semi-Private, Private).
        All raw rate strings are preserved verbatim; plain-numeric cells
        carry a Decimal string and non-numeric cells (Unlisted / GST /
        malformed) carry ``None`` plus a status requiring manual review.
        Ward rates are used DIRECTLY — no base column and no ward multiplier.
Railway: empty store, status "pending_catalogue". CGHS data can never be
        loaded into it.
"""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .models import RateCatalogueRecord

ROOT = Path(__file__).resolve().parent.parent
# Read-only CGHS catalogue: repository data/ in development, bundled
# alongside the executable in a frozen build (resource_root resolves it).
CGHS_CATALOGUE_JSON = ROOT / "data" / "catalogue" / "cghs_rates.json"
# Phase 7: runtime Railway catalogue (user-imported CSV; gitignored — it
# only exists after an explicit import in this workspace).
# Phase 10: inside a frozen build this is writable user data under
# %LOCALAPPDATA%\GovClaimStudio\catalogue\ — never inside the package.
from .paths import railway_catalogue_file as _railway_catalogue_file
RAILWAY_CATALOGUE_JSON = _railway_catalogue_file()

EXPECTED_CGHS_RECORDS = 2594
RATE_COLUMNS = ("rate_general", "rate_semi_private", "rate_private")
WARD_TO_COLUMN = {
    "general": "rate_general",
    "semi": "rate_semi_private",
    "semi_private": "rate_semi_private",
    "private": "rate_private",
}
RATE_STATUSES = frozenset(
    {"numeric", "unlisted", "gst_extra", "gst_inclusive", "malformed"})

__all__ = [
    "CGHSRateCatalogue",
    "RailwayRateCatalogue",
    "RailwayRateRecord",
    "RateCatalogueError",
    "CGHS_CATALOGUE_JSON",
    "RAILWAY_CATALOGUE_JSON",
    "EXPECTED_CGHS_RECORDS",
    "RATE_COLUMNS",
    "WARD_TO_COLUMN",
    "RATE_STATUSES",
]


class RateCatalogueError(RuntimeError):
    """Raised when a catalogue fails validation or a scheme boundary is hit."""


class CGHSRateCatalogue:
    """Read-only view over the 2,594-record CGHS master catalogue."""

    scheme = "cghs"

    def __init__(self, records: list, source_file: str,
                 source_files: dict | None = None,
                 imported_at: str | None = None):
        self._records = list(records)
        self.source_file = source_file
        self.source_files = dict(source_files or {})
        self.imported_at = imported_at
        self._validate()

    @classmethod
    def load(cls, path: Path = CGHS_CATALOGUE_JSON) -> "CGHSRateCatalogue":
        if not path.exists():
            raise RateCatalogueError(
                f"CGHS catalogue not found: {path}. "
                "Run python tools/import_cghs_catalogue.py first."
            )
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("scheme") != "cghs":
            raise RateCatalogueError(
                "Refusing to load: CGHS catalogue must be marked scheme='cghs'")
        records = [RateCatalogueRecord(scheme="cghs", **row)
                   for row in payload["records"]]
        return cls(records, payload.get("source_file", ""),
                   payload.get("source_files"), payload.get("imported_at"))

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
            raise RateCatalogueError(
                f"CGHS catalogue Sr. No sequence is not 1..{EXPECTED_CGHS_RECORDS}")
        for r in self._records:
            if not r.code or not r.description or not r.speciality:
                raise RateCatalogueError(f"record {r.sr} has empty mandatory text")
            if not r.tier or not r.facility:
                raise RateCatalogueError(
                    f"record {r.sr} missing tier/facility provenance")
            for col in RATE_COLUMNS:
                raw = getattr(r, f"{col}_raw")
                status = getattr(r, f"{col}_status")
                value = getattr(r, col)
                if not raw:
                    raise RateCatalogueError(f"record {r.sr} missing {col} raw")
                if status not in RATE_STATUSES:
                    raise RateCatalogueError(
                        f"record {r.sr} invalid {col} status: {status!r}")
                if status == "numeric":
                    try:
                        Decimal(value)
                    except (InvalidOperation, TypeError):
                        raise RateCatalogueError(
                            f"record {r.sr} missing numeric {col}") from None
                elif value is not None:
                    raise RateCatalogueError(
                        f"record {r.sr} non-numeric {col} must not carry a "
                        "computed rate")
            if not r.source_file or not r.source_rows:
                raise RateCatalogueError(f"record {r.sr} missing provenance")

    def __len__(self) -> int:
        return len(self._records)

    def __iter__(self):
        return iter(self._records)

    @property
    def status(self) -> dict:
        counts = {col: sum(1 for r in self._records if getattr(r, col) is not None)
                  for col in RATE_COLUMNS}
        return {
            "scheme": "cghs",
            "status": "imported",
            "count": len(self._records),
            "columns": list(RATE_COLUMNS),
            "ward_column_map": dict(WARD_TO_COLUMN),
            "rate_source": "direct_master_ward_rates",
            "source_file": self.source_file,
            "source_files": dict(self.source_files),
            "imported_at": self.imported_at,
            "numeric_rate_counts": counts,
        }

    def get(self, code: str) -> RateCatalogueRecord:
        for r in self._records:
            if r.code == code:
                return r
        raise KeyError(code)


class RailwayRateRecord:
    """One imported Railway catalogue row.

    Structure is whatever the user's own Railway rate list contains:
    ``rates`` keeps the ORIGINAL column headers and ORIGINAL cell strings
    — nothing is renamed, renamed columns are never invented, and no
    a base-rate column is never selected (the selected ward column is used directly
    until the actual structure is inspected and confirmed).
    """

    scheme = "railway"

    def __init__(self, code: str, description: str, rates: dict,
                 speciality: str = "", source_file: str = "",
                 source_row: int = 0, sr: int = 0):
        self.code = str(code)
        self.description = str(description)
        self.rates = dict(rates)            # {original header: original text}
        self.speciality = str(speciality or "")
        self.source_file = str(source_file or "")
        self.source_row = int(source_row or 0)
        self.sr = int(sr or 0)
        self.source_page = self.source_row   # CSV rows: provenance = row no.

    def to_dict(self) -> dict:
        return {
            "scheme": "railway",
            "code": self.code,
            "description": self.description,
            "rates": dict(self.rates),
            "speciality": self.speciality,
            "source_file": self.source_file,
            "source_row": self.source_row,
            "sr": self.sr,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "RailwayRateRecord":
        return cls(
            code=d.get("code", ""),
            description=d.get("description", ""),
            rates=d.get("rates") or {},
            speciality=d.get("speciality", ""),
            source_file=d.get("source_file", ""),
            source_row=d.get("source_row", 0),
            sr=d.get("sr", 0),
        )


class RailwayRateCatalogue:
    """Railway rate store — intentionally empty until a real Railway
    catalogue is supplied (Phase 0 audit: none provided).

    Phase 7 adds a controlled CSV import path: records carry the user's
    own columns verbatim, every import appends to an audit history, and
    importing CGHS data here remains forbidden at every entry point.
    Production calculations stay disabled: no ward rate column is
    always None until the actual base-rate structure is confirmed.
    """

    scheme = "railway"

    def __init__(self, path: Path | None = None):
        self._records: list = []
        self.source_file = ""
        self.status_code = "pending_catalogue"
        self.columns: list = []          # original rate-column headers
        self.history: list = []          # import audit events
        self.path: Path | None = Path(path) if path else None

    # -- persistence -------------------------------------------------------
    @classmethod
    def load(cls, path: Path) -> "RailwayRateCatalogue":
        """Load a Railway catalogue file. Refuses CGHS-sourced data."""
        if not path.exists():
            raise RateCatalogueError(f"Railway catalogue not found: {path}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("scheme") != "railway":
            raise RateCatalogueError(
                "Refusing to load: catalogue is not marked as scheme='railway' "
                "(CGHS rates must never enter the Railway store)"
            )
        store = cls(path=path)
        store._records = [
            RailwayRateRecord.from_dict(r)
            for r in payload.get("records", [])
            if isinstance(r, dict)
        ]
        store.source_file = payload.get("source_file", str(path))
        store.columns = list(payload.get("columns", []))
        store.history = [h for h in payload.get("history", [])
                         if isinstance(h, dict)]
        store.status_code = "imported" if store._records \
            else "pending_catalogue"
        return store

    @classmethod
    def load_installed(cls, path: Path) -> "RailwayRateCatalogue":
        """AppContext entry point: load when the file exists, otherwise
        stay honestly pending (no fabricated records)."""
        if path is not None and Path(path).exists():
            return cls.load(Path(path))
        store = cls(path=Path(path) if path else None)
        return store

    def save(self) -> None:
        if self.path is None:
            raise RateCatalogueError("Railway catalogue has no storage path")
        payload = {
            "scheme": "railway",
            "source_file": self.source_file,
            "imported_at": (self.history[-1].get("at") if self.history
                            else None),
            "record_count": len(self._records),
            "columns": list(self.columns),
            "history": list(self.history),     # at calculation time only
            "records": [r.to_dict() for r in self._records],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=1),
            encoding="utf-8")

    # -- imports -----------------------------------------------------------
    def import_records(self, records: list, source_file: str,
                       columns: list | None = None,
                       history_event: dict | None = None) -> None:
        """Explicit import path — guarded against CGHS records.

        Appends (never silently replaces) and records an audit event.
        """
        for r in records:
            scheme = getattr(r, "scheme", None) or (
                r.get("scheme") if isinstance(r, dict) else None)
            if scheme != "railway":
                raise RateCatalogueError(
                    "Refusing import: record is not scheme='railway'"
                )
        existing = {r.code for r in self._records}
        for r in records:
            obj = r if isinstance(r, RailwayRateRecord) \
                else RailwayRateRecord.from_dict(r)
            if obj.code in existing:
                raise RateCatalogueError(
                    f"Refusing import: duplicate code {obj.code} would "
                    "overwrite an existing record")
            existing.add(obj.code)
            self._records.append(obj)
        if columns:
            for c in columns:
                if c not in self.columns:
                    self.columns.append(c)
        if source_file:
            self.source_file = source_file
        if self._records:
            self.status_code = "imported"
        if history_event:
            self.history.append(dict(history_event))

    # -- access ------------------------------------------------------------
    def get(self, code: str) -> RailwayRateRecord:
        for r in self._records:
            if r.code == code:
                return r
        raise KeyError(code)

    def __len__(self) -> int:
        return len(self._records)

    def __iter__(self):
        return iter(self._records)

    @property
    def status(self) -> dict:
        pending = not self._records
        return {
            "scheme": "railway",
            "status": "pending_catalogue" if pending else "imported",
            "count": len(self._records),
            "columns": list(self.columns),
            "source_file": self.source_file,
            "history_count": len(self.history),
            "note": (
                "Railway rate catalogue not supplied yet — import pending. "
                "CGHS rates are never substituted."
                if pending else
                "User-imported Railway catalogue — base-rate structure "
                "not yet confirmed; production calculations disabled."
            ),
        }
