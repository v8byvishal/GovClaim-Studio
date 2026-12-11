"""Import the audited CGHS Semi-Private rate catalogue into JSON.

Reads (read-only) the uploaded catalogue PDF and writes
data/catalogue/cghs_rates.json with all 1,998 records, preserving all
three printed rate columns as raw strings plus provenance (file, page).

Usage:
    .venv/bin/python tools/import_cghs_catalogue.py
    (Windows: .venv\\Scripts\\python tools\\import_cghs_catalogue.py)

No base-rate column is selected. No ward multiplier is applied.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOGUE_PDF = ROOT / "New CGHS rates applicable to empanelled.pdf"
OUT_JSON = ROOT / "data" / "catalogue" / "cghs_rates.json"

EXPECTED = 1998


def import_catalogue() -> dict:
    import pdfplumber  # dependency of the import tool only

    records = []
    with pdfplumber.open(CATALOGUE_PDF) as pdf:
        for page_index, page in enumerate(pdf.pages):
            if page_index < 3:  # front matter (guidelines) — printed pp. 109-111
                continue
            for table in page.extract_tables():
                for row in table:
                    if not row or all(c is None for c in row):
                        continue
                    cells = [(c or "").replace("\n", " ").strip() for c in row]
                    if not cells or not re.match(r"^\d+$", cells[0]):
                        continue  # header / continuation line
                    if len(cells) != 7:
                        raise SystemExit(
                            f"page {page_index + 1}: unexpected column count {len(cells)}: {cells[:3]}"
                        )
                    sr, code, desc, non_nabh, nabh, super_sp, speciality = cells
                    records.append({
                        "sr": int(sr),
                        "code": code,
                        "description": desc,
                        "rate_non_nabh_raw": non_nabh,
                        "rate_nabh_raw": nabh,
                        "rate_super_speciality_raw": super_sp,
                        "speciality": speciality,
                        "source_file": CATALOGUE_PDF.name,
                        "source_page": page_index + 1,
                    })

    # --- validation (same checks as the Phase 0 audit) ---
    if len(records) != EXPECTED:
        raise SystemExit(f"expected {EXPECTED} records, got {len(records)}")
    codes = [r["code"] for r in records]
    if len(set(codes)) != len(codes):
        raise SystemExit("duplicate CGHS codes detected")
    srs = [r["sr"] for r in records]
    if srs != list(range(1, EXPECTED + 1)):
        raise SystemExit("Sr. No sequence is not 1..1998")
    num = re.compile(r"^\d+(\.\d+)?$")
    for r in records:
        for key in ("rate_non_nabh_raw", "rate_nabh_raw", "rate_super_speciality_raw"):
            if not num.match(r[key]):
                raise SystemExit(f"non-numeric {key} at Sr {r['sr']}: {r[key]!r}")
        if not r["code"] or not r["description"] or not r["speciality"]:
            raise SystemExit(f"empty mandatory text at Sr {r['sr']}")

    payload = {
        "scheme": "cghs",
        "source_file": CATALOGUE_PDF.name,
        "imported_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "record_count": len(records),
        "rate_columns": ["rate_non_nabh", "rate_nabh", "rate_super_speciality"],
        "base_rate_column": None,   # pending user confirmation (Phase 1 rule)
        "ward_multiplier_applied": False,
        "records": records,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")
    return payload


if __name__ == "__main__":
    result = import_catalogue()
    print(f"imported {result['record_count']} CGHS records -> {OUT_JSON}")
    print("base_rate_column: None (pending confirmation); ward_multiplier_applied: False")
    sys.exit(0)
