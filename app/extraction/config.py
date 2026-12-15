"""Phase 9.6 — centralized extraction configuration (Section I).

One typed, versioned configuration object holds the tunables that used to
be scattered across extraction modules: patient field aliases, date/time
formats, department aliases, table column mappings, OCR fallback,
confidence thresholds, duplicate-detection safety settings, PDF layout
and reconciliation settings.

Hard rules:

* Safe defaults — `load_config()` NEVER raises. A missing file, corrupt
  JSON, invalid values or an unknown version all fall back to built-in
  defaults with an explicit warning (never a silent partial merge).
* Safety floors — financial reconciliation tolerance must stay 0 paise
  and duplicate detection must stay exact-identity-only; overrides that
  would weaken either are rejected with a warning and the defaults win.
* No business rules live here — encryption, scheme isolation, PIN
  gating and Decimal/paise arithmetic are code, not configuration.
* `data/extraction_config.json` (git-ignored) may override any optional
  section; ``GOVCLAIM_EXTRACTION_CONFIG_PATH`` redirects the file for
  tests.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, asdict
from typing import Optional

__all__ = [
    "CONFIG_VERSION", "ExtractionConfig", "ConfigError",
    "load_config", "config_file", "default_config",
]

CONFIG_VERSION = 1


class ConfigError(ValueError):
    """Invalid configuration payload (never silently corrected)."""


# ---------------------------------------------------------------------------
# Section schemas
# ---------------------------------------------------------------------------

@dataclass
class FieldAliasConfig:
    """Label aliases per primary patient/bill field (Section I.1).

    Values are REGEX fragments matched against label text only — never
    against patient values. Order within a field is priority order.
    """
    # patient_name
    patient_name: list = field(default_factory=lambda: [
        r"patient\s*name", r"name\s*of\s*patient", r"pt\.?\s*name",
        r"^name",
    ])
    age: list = field(default_factory=lambda: [r"age"])
    sex: list = field(default_factory=lambda: [r"sex", r"gender"])
    bill_number: list = field(default_factory=lambda: [
        r"bill\s*(?:no|number)", r"invoice\s*(?:no|number)",
        r"ip\s*bill\s*(?:no|number)", r"bill\s*id",
    ])
    bpl: list = field(default_factory=lambda: [
        r"bpl\s*(?:status|no|number)", r"bpl",
        r"below\s*poverty\s*line",
    ])
    ip_number: list = field(default_factory=lambda: [
        r"ip\s*(?:no|number)", r"ipd\s*(?:no|number)",
        r"inpatient\s*(?:no|number)", r"admission\s*(?:no|number)",
    ])
    uhid: list = field(default_factory=lambda: [
        r"uhid\s*(?:no|number)?", r"hospital\s*(?:unique\s*)?(?:health\s*)?id",
        r"mr\s*(?:no|number)", r"unique\s*health\s*id",
    ])
    doctor: list = field(default_factory=lambda: [
        r"treating\s*doctor", r"consulting\s*doctor",
        r"doctor\s*(?:name)?", r"physician\s*(?:name)?",
        r"consultant",
    ])
    doa: list = field(default_factory=lambda: [
        r"doa", r"date\s*of\s*admission",
        r"admission\s*(?:date|time)", r"adm\.?\s*(?:date|time)",
        r"admission\s*date\s*&\s*time",
    ])
    dod: list = field(default_factory=lambda: [
        r"dod", r"date\s*of\s*discharge",
        r"discharge\s*(?:date|time)", r"disch\.?\s*(?:date|time)",
    ])
    bill_date: list = field(default_factory=lambda: [
        r"bill\s*date", r"billing\s*date", r"date\s*of\s*bill",
        r"invoice\s*date", r"bill\s*generated\s*(?:on|date)",
        r"date",   # bare 'Date :' — lowest priority (see schema.py)
    ])

    def validate(self) -> None:
        for name, pats in asdict(self).items():
            if not isinstance(pats, list) or not pats:
                raise ConfigError(f"field_aliases.{name} must be a non-empty list")
            for p in pats:
                if not isinstance(p, str) or not p.strip():
                    raise ConfigError(
                        f"field_aliases.{name} entries must be non-empty strings")
                re.compile(p, re.IGNORECASE)  # raises on bad regex


@dataclass
class DateFormatConfig:
    """Accepted printed date/time formats (raw is always preserved)."""
    date_formats: list = field(default_factory=lambda: [
        "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d-%b-%Y", "%d %b %Y",
        "%d.%m.%Y", "%m/%d/%Y",
    ])
    time_formats: list = field(default_factory=lambda: [
        "%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M%p", "%I:%M:%S %p",
    ])
    output_date: str = "%Y-%m-%d"
    output_time: str = "%H:%M"

    def validate(self) -> None:
        if not self.date_formats:
            raise ConfigError("date_formats.date_formats must not be empty")
        if not self.output_date or not self.output_time:
            raise ConfigError("date_formats output patterns must not be empty")


@dataclass
class DepartmentAliasConfig:
    """Alternate names for known departments (layout-adaptive matching)."""
    aliases: dict = field(default_factory=lambda: {
        "IP Pharmacy": ["ip pharmacy", "inpatient pharmacy", "ipd pharmacy"],
        "OP Pharmacy": ["op pharmacy", "outpatient pharmacy", "opd pharmacy"],
        "OT Pharmacy": ["ot pharmacy", "operation theatre pharmacy"],
        "Cathlab Consumables": ["cathlab consumables", "cath lab consumables",
                                "catheterisation lab"],
        "OT Consumables": ["ot consumables", "operation theatre consumables"],
        "Ward Consumables": ["ward consumables", "floor consumables"],
        "Investigations": ["investigations", "diagnostics", "lab investigations",
                           "pathology"],
        "Procedures": ["procedures", "surgical procedures", "operation charges"],
    })

    def validate(self) -> None:
        if not isinstance(self.aliases, dict):
            raise ConfigError("department_aliases.aliases must be a dict")
        for k, v in self.aliases.items():
            if not isinstance(k, str) or not isinstance(v, list) or \
                    not all(isinstance(s, str) and s for s in v):
                raise ConfigError(
                    "department_aliases entries must map str -> list[str]")


@dataclass
class TableColumnConfig:
    """Item-table column name hints per layout family (labels only)."""
    common_columns: list = field(default_factory=lambda: [
        "sl", "code", "description", "hsn", "pmis", "qty", "unit",
        "rate", "amount", "department", "payer", "patient",
    ])

    def validate(self) -> None:
        if not self.common_columns:
            raise ConfigError("table_columns.common_columns must not be empty")


@dataclass
class OcrConfig:
    """Offline OCR fallback (Section J.3) — never an online service."""
    enabled: bool = True
    engine: str = "tesseract"        # local engine only; no cloud endpoints
    language: str = "eng"
    min_chars_per_page: int = 40     # below this a page is 'unreliable'
    ocr_review_confidence: str = "low"   # OCR fields never get 'high'

    def validate(self) -> None:
        if self.engine not in ("tesseract", "none"):
            raise ConfigError("ocr.engine must be 'tesseract' or 'none' "
                              "(external/cloud OCR is not permitted)")
        if self.min_chars_per_page < 10:
            raise ConfigError("ocr.min_chars_per_page must be >= 10")
        if self.ocr_review_confidence not in ("medium", "low"):
            raise ConfigError("ocr.ocr_review_confidence must be medium|low")


@dataclass
class ConfidenceConfig:
    """Confidence vocabulary + review threshold."""
    levels: list = field(default_factory=lambda: ["high", "medium", "low"])
    review_levels: list = field(default_factory=lambda: ["medium", "low"])

    def validate(self) -> None:
        if self.levels != ["high", "medium", "low"]:
            raise ConfigError("confidence.levels must be ['high','medium','low']")
        if not set(self.review_levels) <= set(self.levels):
            raise ConfigError("confidence.review_levels must be a subset of levels")


@dataclass
class DuplicateConfig:
    """Duplicate detection safety floors — mirrors the exact-identity
    engine (app/duplicates.py). Overrides may NOT weaken these."""
    exact_identity_only: bool = True
    min_shared_tokens: int = 3

    def validate(self) -> None:
        if self.exact_identity_only is not True:
            raise ConfigError(
                "duplicate_detection.exact_identity_only must stay True "
                "(non-exact merges are not permitted by configuration)")
        if self.min_shared_tokens < 3:
            raise ConfigError(
                "duplicate_detection.min_shared_tokens must be >= 3 "
                "(engine safety floor)")


@dataclass
class ReconciliationConfig:
    """Financial reconciliation (Section F) — exact paise only."""
    tolerance_paise: int = 0
    record_all_discrepancies: bool = True
    never_adjust_source: bool = True

    def validate(self) -> None:
        if self.tolerance_paise != 0:
            raise ConfigError(
                "reconciliation.tolerance_paise must be 0 — printed "
                "amounts are never adjusted to force totals to match")
        if self.record_all_discrepancies is not True or \
                self.never_adjust_source is not True:
            raise ConfigError(
                "reconciliation.record_all_discrepancies / never_adjust_source "
                "must stay True")


@dataclass
class PdfLayoutConfig:
    """Typography hints for generated PDFs (letterhead margins live in
    app/settings.py — not duplicated here)."""
    body_font_size: float = 8.5
    table_font_size: float = 7.6
    repeat_table_headers: bool = True

    def validate(self) -> None:
        if not (6.0 <= self.body_font_size <= 14.0):
            raise ConfigError("pdf_layout.body_font_size out of range 6–14")
        if not (6.0 <= self.table_font_size <= 14.0):
            raise ConfigError("pdf_layout.table_font_size out of range 6–14")
        if self.repeat_table_headers is not True:
            raise ConfigError("pdf_layout.repeat_table_headers must stay True")


# ---------------------------------------------------------------------------
# Root config
# ---------------------------------------------------------------------------

_SECTIONS = {
    "field_aliases": FieldAliasConfig,
    "date_formats": DateFormatConfig,
    "department_aliases": DepartmentAliasConfig,
    "table_columns": TableColumnConfig,
    "ocr": OcrConfig,
    "confidence": ConfidenceConfig,
    "duplicate_detection": DuplicateConfig,
    "reconciliation": ReconciliationConfig,
    "pdf_layout": PdfLayoutConfig,
}


@dataclass
class ExtractionConfig:
    version: int = CONFIG_VERSION
    field_aliases: FieldAliasConfig = field(default_factory=FieldAliasConfig)
    date_formats: DateFormatConfig = field(default_factory=DateFormatConfig)
    department_aliases: DepartmentAliasConfig = field(
        default_factory=DepartmentAliasConfig)
    table_columns: TableColumnConfig = field(default_factory=TableColumnConfig)
    ocr: OcrConfig = field(default_factory=OcrConfig)
    confidence: ConfidenceConfig = field(default_factory=ConfidenceConfig)
    duplicate_detection: DuplicateConfig = field(default_factory=DuplicateConfig)
    reconciliation: ReconciliationConfig = field(default_factory=ReconciliationConfig)
    pdf_layout: PdfLayoutConfig = field(default_factory=PdfLayoutConfig)

    def validate(self) -> None:
        if self.version != CONFIG_VERSION:
            raise ConfigError(
                f"unsupported config version {self.version} "
                f"(expected {CONFIG_VERSION})")
        for sec in _SECTIONS.values():
            getattr(self, _section_name(sec)).validate()

    def to_dict(self) -> dict:
        return asdict(self)


def _section_name(cls) -> str:
    for name, c in _SECTIONS.items():
        if c is cls:
            return name
    raise KeyError(cls)


def default_config() -> ExtractionConfig:
    return ExtractionConfig()


def config_file() -> str:
    env = os.environ.get("GOVCLAIM_EXTRACTION_CONFIG_PATH")
    if env:
        return env
    try:
        from ..paths import is_frozen, user_data_dir
        if is_frozen():
            # Phase 10: the frozen app resolves its optional config from
            # %LOCALAPPDATA%\GovClaimStudio (never inside the package).
            return str(user_data_dir() / "extraction_config.json")
    except Exception:      # pragma: no cover - defensive
        pass
    return os.path.join("data", "extraction_config.json")


def load_config(path: Optional[str] = None) -> tuple:
    """Load configuration with a safe fallback. Returns (config, warnings).

    NEVER raises: missing/corrupt/invalid files yield defaults plus an
    explicit warning describing what was ignored.
    """
    target = path or config_file()
    warnings: list = []
    base = default_config()
    try:
        with open(target, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        return base, warnings
    except (json.JSONDecodeError, OSError) as exc:
        warnings.append(
            f"config_unreadable: {target} ({exc}) — built-in defaults used")
        return base, warnings

    if not isinstance(raw, dict):
        warnings.append(
            f"config_invalid: {target} is not a JSON object — defaults used")
        return base, warnings

    known = {"version", *_SECTIONS}
    unknown = sorted(set(raw) - known)
    if unknown:
        warnings.append(
            "config_unknown_keys: " + ", ".join(unknown) + " ignored")
    if "version" in raw and raw["version"] != CONFIG_VERSION:
        warnings.append(
            f"config_version: unsupported version {raw['version']!r} — "
            "defaults used")
        return base, warnings

    merged: dict = {"version": CONFIG_VERSION}
    for name, cls in _SECTIONS.items():
        section_raw = raw.get(name)
        if section_raw is None:
            merged[name] = cls()
            continue
        if not isinstance(section_raw, dict):
            warnings.append(
                f"config_invalid_section: {name} is not an object — defaults used")
            merged[name] = cls()
            continue
        try:
            merged[name] = cls(**{
                k: v for k, v in section_raw.items()
                if k in cls.__dataclass_fields__})
        except TypeError as exc:
            warnings.append(
                f"config_invalid_section: {name} ({exc}) — defaults used")
            merged[name] = cls()

    cfg = ExtractionConfig(**merged)
    try:
        cfg.validate()
    except ConfigError as exc:
        warnings.append(f"config_rejected: {exc} — built-in defaults used")
        return base, warnings
    return cfg, warnings
