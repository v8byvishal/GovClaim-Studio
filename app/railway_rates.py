"""Phase 7 — Railway rate catalogue CSV import (independent of CGHS).

Hard rules:

* No Railway catalogue was supplied with the Phase 0 inputs — nothing
  here fabricates records, codes, rates or a base-rate structure. The
  store stays ``pending_catalogue`` until the user explicitly imports
  their own list.
* Column MAPPING, not column invention: the CSV must provide ``code``
  and ``description`` (auto-detected or explicitly mapped); every other
  column is preserved VERBATIM with its original header and original
  cell text as a rate column. ``base_rate_column`` is never selected.
* Duplicate codes (identical rows) are reported and skipped; conflicting
  rows (same code, different content) are reported and NEVER imported —
  no silent pick of either version, no overwrite of existing records.
* Every import records source filename + timestamp + summary in the
  catalogue history and exports the validated records back out.
* CGHS data can never enter this path (scheme guard + record guard).
"""
from __future__ import annotations

import re
from typing import Optional

from .catalogue import RailwayRateRecord

__all__ = [
    "TEMPLATE_COLUMNS", "parse_railway_csv", "detect_column_map",
    "preview_import", "apply_import", "export_records_csv",
    "RAILWAY_TEMPLATE_COLUMNS_DOC",
]

# The documented template: code + description required; speciality
# optional; any additional header becomes a preserved rate column.
TEMPLATE_COLUMNS = ["code", "description", "speciality"]
RAILWAY_TEMPLATE_COLUMNS_DOC = (
    "Required columns: code, description. Optional: speciality. Any "
    "further columns (e.g. the rate columns printed in your Railway "
    "list) are preserved verbatim with their original headers — the "
    "base-rate structure is NOT assumed. Rename or add columns to match "
    "your source; map code/description at import if the headers differ."
)

_CODE_HEADERS = ("code", "tariff code", "sr code", "item code",
                 "rate code", "cghs code")
_DESC_HEADERS = ("description", "item description", "item", "particulars",
                 "service", "procedure", "service description")
_SPEC_HEADERS = ("speciality", "specialty", "department", "category")


def parse_railway_csv(text: str) -> dict:
    """Parse a Railway rate CSV into headers + raw cell rows.

    Raises ValueError on empty input or a header row that is too short —
    nothing is guessed.
    """
    import csv
    import io
    if not isinstance(text, str) or not text.strip():
        raise ValueError("CSV text is empty")
    reader = csv.reader(io.StringIO(text))
    try:
        headers = [str(h or "").strip() for h in next(reader)]
    except StopIteration:
        raise ValueError("CSV has no header row")
    headers = [h for h in headers if h]
    if len(headers) < 2:
        raise ValueError("CSV header needs at least code and description "
                         "columns")
    if len({h.casefold() for h in headers}) != len(headers):
        raise ValueError("CSV header contains duplicate column names")
    rows = []
    for i, cells in enumerate(reader, start=2):   # header = line 1
        if not any(str(c or "").strip() for c in cells):
            continue
        rows.append({"row_no": i,
                     "cells": {headers[j]: (str(cells[j]).strip()
                                            if j < len(cells) else "")
                               for j in range(len(headers))}})
    if not rows:
        raise ValueError("CSV contains no data rows")
    return {"headers": headers, "rows": rows}


def detect_column_map(headers: list, column_map: Optional[dict] = None
                      ) -> dict:
    """Resolve code/description/speciality columns.

    Auto-detection by normalized header name; an explicit ``column_map``
    wins. Rate columns = every header that is not one of these. Raises
    ValueError when code or description cannot be resolved — the importer
    never guesses which column is which.
    """
    norm = {re.sub(r"[^a-z0-9]+", " ", h.casefold()).strip(): h
            for h in headers}
    resolved = {"code": None, "description": None, "speciality": None}
    if column_map:
        if not isinstance(column_map, dict):
            raise ValueError("column_map must be an object")
        for key in ("code", "description", "speciality"):
            want = str(column_map.get(key) or "").strip()
            if want:
                if want not in headers:
                    raise ValueError(
                        f"column_map.{key} = '{want}' is not a CSV header "
                        f"(headers: {', '.join(headers)})")
                resolved[key] = want
    if not resolved["code"]:
        for cand in _CODE_HEADERS:
            if cand in norm:
                resolved["code"] = norm[cand]
                break
    if not resolved["description"]:
        for cand in _DESC_HEADERS:
            if cand in norm:
                resolved["description"] = norm[cand]
                break
    if not resolved["speciality"]:
        for cand in _SPEC_HEADERS:
            if cand in norm:
                resolved["speciality"] = norm[cand]
                break
    if not resolved["code"] or not resolved["description"]:
        raise ValueError(
            "could not resolve code/description columns — headers: "
            f"{', '.join(headers)} (pass an explicit column_map)")
    used = {v for v in resolved.values() if v}
    resolved["rate_columns"] = [h for h in headers if h not in used]
    if not resolved["rate_columns"]:
        raise ValueError("no rate columns found beyond code/description — "
                         "nothing to import")
    return resolved


def _norm_rate(value: str) -> Optional[str]:
    """Numeric check for a rate cell (accepts commas/spaces). Returns the
    normalized numeric string, or None when the cell is not numeric.
    Empty cells are allowed (absent rate) and preserved as ''."""
    v = str(value or "").strip()
    if v in ("", "-", "—", "NA", "N/A", "na", "n/a"):
        return ""
    v2 = v.replace(",", "").replace(" ", "")
    try:
        float(v2)
    except ValueError:
        return None
    return v2


def _row_fingerprint(code: str, description: str, rates: dict,
                     speciality: str) -> tuple:
    return (code, description, speciality,
            tuple(sorted((k, _norm_rate(v) if _norm_rate(v) is not None
                          else str(v)) for k, v in rates.items())))


def preview_import(parsed: dict, column_map: Optional[dict],
                   existing, source: str = "", now: str = "") -> dict:
    """Validate a parsed Railway CSV against the current store.

    PREVIEW only — nothing is stored. Row statuses:
      ok        → will be imported
      duplicate → identical row (same code + content) already in file or
                  store — skipped, never doubled
      conflict  → same code with DIFFERENT content — reported, never
                  imported, never auto-resolved
      invalid   → missing code/description or non-numeric rate cell
    """
    headers = parsed["headers"]
    cmap = detect_column_map(headers, column_map)
    existing_by_code = {}
    for r in existing or []:
        code = getattr(r, "code", None) or (
            r.get("code") if isinstance(r, dict) else None)
        if code:
            existing_by_code[code] = r

    seen: dict = {}          # code -> (row_no, fingerprint, source)
    rows_out = []
    summary = {"total": 0, "ok": 0, "duplicate": 0, "conflict": 0,
               "invalid": 0, "will_import": 0, "will_skip": 0}
    for row in parsed["rows"]:
        summary["total"] += 1
        cells = row["cells"]
        code = str(cells.get(cmap["code"], "")).strip()
        desc = str(cells.get(cmap["description"], "")).strip()
        spec = str(cells.get(cmap["speciality"], "")).strip() \
            if cmap.get("speciality") else ""
        rates = {h: str(cells.get(h, "")).strip()
                 for h in cmap["rate_columns"]}
        status, action, issues = "ok", "will_import", []

        if not code:
            status, action = "invalid", "will_skip"
            issues.append("missing code")
        elif not desc:
            status, action = "invalid", "will_skip"
            issues.append("missing description")
        else:
            bad = [h for h, v in rates.items() if _norm_rate(v) is None]
            if bad:
                status, action = "invalid", "will_skip"
                issues.append("non-numeric rate cell(s): " + ", ".join(bad))
            fp = _row_fingerprint(code, desc, rates, spec)
            if code in seen:
                prev_row, prev_fp, _ = seen[code]
                if prev_fp == fp:
                    status, action = "duplicate", "will_skip"
                    issues.append(f"duplicate of row {prev_row} (identical "
                                  "code and content) — skipped")
                else:
                    status, action = "conflict", "will_skip"
                    issues.append(
                        f"conflict: row {prev_row} already defines {code} "
                        "with DIFFERENT content — neither is auto-chosen; "
                        "resolve in the source file and re-import")
            elif code in existing_by_code:
                ex = existing_by_code[code]
                ex_rates = getattr(ex, "rates", None) or (
                    ex.get("rates") if isinstance(ex, dict) else {}) or {}
                ex_fp = _row_fingerprint(
                    code,
                    getattr(ex, "description", None) or
                    (ex.get("description") if isinstance(ex, dict) else ""),
                    ex_rates,
                    getattr(ex, "speciality", "") or "")
                if ex_fp == fp:
                    status, action = "duplicate", "will_skip"
                    issues.append(
                        f"identical record {code} already in the store — "
                        "skipped")
                else:
                    status, action = "conflict", "will_skip"
                    issues.append(
                        f"store already holds {code} with DIFFERENT "
                        "content — existing record preserved, this row "
                        "not imported (no silent overwrite)")
            else:
                seen[code] = (row["row_no"], fp, source)

        summary[status] = summary.get(status, 0) + 1
        if action in summary:
            summary[action] = summary.get(action, 0) + 1
        rows_out.append({
            "row_no": row["row_no"],
            "code": code,
            "description": desc,
            "speciality": spec,
            "rates": rates,
            "status": status,
            "action": action,
            "issues": issues,
        })

    return {
        "source": source,
        "at": now,
        "column_map": cmap,
        "headers": headers,
        "rows": rows_out,
        "summary": summary,
        "existing_records": len(existing_by_code),
    }


def apply_import(preview: dict, catalogue, source: str = "",
                 now: str = "") -> dict:
    """Apply a validated preview to the Railway catalogue.

    Only ``will_import`` rows are written; every applied row keeps its
    original rate columns and original cell text. The batch is recorded
    in the catalogue history (source + date + summary) and persisted.
    Returns {"applied": n, "skipped": n}.
    """
    applied = skipped = 0
    new_records = []
    for row in preview.get("rows", []):
        if row.get("action") != "will_import":
            skipped += 1
            continue
        new_records.append(RailwayRateRecord(
            code=row["code"],
            description=row["description"],
            rates=dict(row["rates"]),
            speciality=row.get("speciality", ""),
            source_file=source,
            source_row=row.get("row_no", 0),
            sr=len(catalogue) + len(new_records) + 1,
        ))
        applied += 1
    if new_records:
        catalogue.import_records(
            new_records, source_file=source,
            columns=preview.get("column_map", {}).get("rate_columns"),
            history_event={
                "at": now,
                "source": source,
                "applied": applied,
                "skipped": skipped,
                "summary": preview.get("summary", {}),
                "rate_columns": preview.get("column_map", {})
                    .get("rate_columns", []),
                "base_rate_column": None,
            })
        catalogue.save()
    return {"applied": applied, "skipped": skipped}


def export_records_csv(catalogue) -> tuple:
    """Export the validated imported records (original columns kept)."""
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    rate_cols = list(getattr(catalogue, "columns", []) or [])
    w.writerow(["code", "description", "speciality"] + rate_cols +
               ["source_file", "source_row"])
    n = 0
    for r in catalogue:
        w.writerow([r.code, r.description, r.speciality] +
                   [str(r.rates.get(c, "")) for c in rate_cols] +
                   [r.source_file, r.source_row])
        n += 1
    return buf.getvalue(), n
