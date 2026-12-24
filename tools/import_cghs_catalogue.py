"""Import the CGHS master rate lists (three XLSX workbooks) into JSON.

The three workbooks in the repository root are the authoritative CGHS rate
source:

    Cghs_Rate GENERAL WARD.xlsx      -> rate_general
    CGHS SEMI PRIVATE WARD.xlsx      -> rate_semi_private
    CGHS PRIVATE WARD.xlsx           -> rate_private

Each workbook has header row 2 and 2,594 data rows (rows 3..2596), with
2,594 unique CGHS codes and zero duplicate/blank codes. All three lists use
the same code set and identical non-rate columns; only the printed ward
rates differ. Every raw cell string is preserved verbatim — including
"Unlisted.00", "+GST", "Inclusive of GST" and the malformed "23512.5.00"
entry — and never silently coerced into a number. Ambiguous raw strings
are marked with a per-ward status and have ``null`` numeric rate: they
require explicit human review, not automatic calculation.

No multiplier and no base-rate column are used: the selected ward's
master workbook rate is the direct rate.

Reads the workbooks read-only, verifies their SHA-256 checksums, and writes
``data/catalogue/cghs_rates.json``.

Usage:
    python tools/import_cghs_catalogue.py
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_JSON = ROOT / "data" / "catalogue" / "cghs_rates.json"

EXPECTED_RECORDS = 2594
HEADER_ROW = 2
FIRST_DATA_ROW = 3
EXPECTED_HEADER = [
    "SNo.", "Procedure Name", "Speciality Classification",
    "Tier", "Facility", "Ward", "Cghs Code No.", "Rate (₹)",
]

# Ward key -> (workbook filename, printed ward label, expected SHA-256)
MASTER_WORKBOOKS = {
    "general": (
        "Cghs_Rate GENERAL WARD.xlsx",
        "GENERAL WARD",
        "4b6541d6995f607f3ae217a509fac220f0b15ecbc99be4246c984fb5d91665a4",
    ),
    "semi_private": (
        "CGHS SEMI PRIVATE WARD.xlsx",
        "SEMI PRIVATE WARD",
        "e493be2a5e8c4669b939a436bb06ee1bc810cd0339849eb617848ff4980fee46",
    ),
    "private": (
        "CGHS PRIVATE WARD.xlsx",
        "PRIVATE WARD",
        "b95e0e48d0341f171759eaebcbff4d228ebfa27c692b6f8bf16aaccd5bbd3cfa",
    ),
}

WARD_COLUMN = {
    "general": "rate_general",
    "semi_private": "rate_semi_private",
    "private": "rate_private",
}

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = {"m": MAIN_NS, "r": REL_NS}
_M = "{" + MAIN_NS + "}"
_COL_RE = re.compile(r"^([A-Z]+)")
_NUM_RE = re.compile(r"^\d+(?:\.\d+)?$")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _col_index(ref: str) -> int:
    """Convert Excel column letters (A, B, ...) to a 0-based index."""
    m = _COL_RE.match(ref or "")
    if not m:
        raise ValueError(f"invalid cell reference: {ref!r}")
    idx = 0
    for ch in m.group(1):
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def read_xlsx_rows(path: Path) -> list[tuple[int, list[str]]]:
    """Read the first worksheet of an XLSX file with the Python stdlib.

    Handles shared strings, inline strings, formula cached values and plain
    numeric cells. Returns ``(excel_row_number, cells)`` tuples; cell values
    are the exact XML text strings (never reformatted).
    """
    with zipfile.ZipFile(path) as zf:
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_map = {r.attrib["Id"]: r.attrib["Target"] for r in rels}
        sheets = wb.find("m:sheets", NS)
        if sheets is None or not list(sheets):
            raise ValueError(f"{path.name}: workbook has no sheets")
        target = rel_map[sheets[0].attrib["{" + REL_NS + "}id"]]
        sheet_path = target.lstrip("/") if target.startswith("xl/") \
            else "xl/" + target.lstrip("/")

        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sst.findall("m:si", NS):
                shared.append("".join(t.text or "" for t in si.iter(_M + "t")))

        root = ET.fromstring(zf.read(sheet_path))
        sheet_data = root.find("m:sheetData", NS)
        if sheet_data is None:
            raise ValueError(f"{path.name}: sheet has no sheetData")

        rows: list[tuple[int, list[str]]] = []
        for row in sheet_data.findall("m:row", NS):
            row_no = int(row.attrib["r"])
            cells: dict[int, str] = {}
            for c in row.findall("m:c", NS):
                idx = _col_index(c.attrib["r"])
                ctype = c.attrib.get("t")
                v = c.find("m:v", NS)
                inline = c.find("m:is", NS)
                if ctype == "s" and v is not None:
                    val = shared[int(v.text)]
                elif ctype == "inlineStr" and inline is not None:
                    val = "".join(t.text or "" for t in inline.iter(_M + "t"))
                elif v is not None:
                    val = v.text or ""
                else:
                    val = ""
                cells[idx] = val
            width = max(cells) + 1 if cells else 0
            rows.append((row_no, [cells.get(i, "") for i in range(width)]))
    return rows


def parse_rate(raw: str) -> tuple[str | None, str]:
    """Classify an original rate cell without silently coercing its meaning.

    Returns ``(decimal_string_or_None, status)``. Only plain numeric master
    rates produce a Decimal string (paise-quantized). Unlisted, GST-bearing
    and malformed cells stay ``None`` with an explicit status so the UI/PDF
    can demand human review instead of inventing a number.
    """
    text = (raw or "").strip()
    if _NUM_RE.match(text):
        return format(Decimal(text).quantize(Decimal("0.01")), "f"), "numeric"
    if "unlisted" in text.lower():
        return None, "unlisted"
    if "+gst" in text.lower():
        return None, "gst_extra"
    if "inclusive of gst" in text.lower():
        return None, "gst_inclusive"
    return None, "malformed"


def read_master_workbook(ward: str, *, verify_sha256: bool = True
                         ) -> dict[str, dict]:
    """Read one ward master workbook and return ``{code: row_dict}``."""
    filename, ward_label, expected_sha = MASTER_WORKBOOKS[ward]
    path = ROOT / filename
    if not path.is_file():
        raise FileNotFoundError(f"missing CGHS master workbook: {path}")
    digest = sha256_file(path)
    if verify_sha256 and digest != expected_sha:
        raise ValueError(
            f"{filename} SHA-256 mismatch: expected {expected_sha}, "
            f"got {digest} (refusing to import altered rate list)")

    rows = read_xlsx_rows(path)
    by_number = {n: cells for n, cells in rows}
    header = by_number.get(HEADER_ROW)
    if header != EXPECTED_HEADER:
        raise ValueError(f"{filename}: unexpected header row {HEADER_ROW}: "
                         f"{header!r}")
    data = [(n, cells) for n, cells in rows if n >= FIRST_DATA_ROW
            and any(str(x).strip() for x in cells)]
    if len(data) != EXPECTED_RECORDS:
        raise ValueError(f"{filename}: expected {EXPECTED_RECORDS} data rows, "
                         f"got {len(data)}")

    records: dict[str, dict] = {}
    for row_no, cells in data:
        cells = [str(x) for x in cells] + [""] * (len(EXPECTED_HEADER) - len(cells))
        sr_s, desc, speciality, tier, facility, ward_cell, code, rate_raw = cells[:8]
        code = code.strip()
        if not code:
            raise ValueError(f"{filename} row {row_no}: blank CGHS code")
        if code in records:
            raise ValueError(f"{filename} row {row_no}: duplicate code {code}")
        if not sr_s.isdigit() or int(sr_s) != len(records) + 1:
            raise ValueError(f"{filename} row {row_no}: bad SNo. {sr_s!r}")
        if ward_cell != ward_label:
            raise ValueError(f"{filename} row {row_no}: expected ward "
                             f"{ward_label!r}, found {ward_cell!r}")
        if not desc or not speciality:
            raise ValueError(f"{filename} row {row_no}: empty mandatory text")
        numeric, status = parse_rate(rate_raw)
        records[code] = {
            "sr": int(sr_s),
            "code": code,
            "description": desc,
            "speciality": speciality,
            "tier": tier,
            "facility": facility,
            "ward_label": ward_cell,
            "rate_raw": rate_raw,
            "rate": numeric,
            "rate_status": status,
            "source_row": row_no,
        }
    if len(records) != EXPECTED_RECORDS:
        raise ValueError(f"{filename}: expected {EXPECTED_RECORDS} unique codes")
    return records


def import_catalogue(*, verify_sha256: bool = True) -> dict:
    """Build and write the unified 2,594-record CGHS catalogue JSON."""
    ward_data = {w: read_master_workbook(w, verify_sha256=verify_sha256)
                 for w in MASTER_WORKBOOKS}
    codes = list(ward_data["general"])
    for w, data in ward_data.items():
        if list(data) != codes:
            raise ValueError(
                f"{MASTER_WORKBOOKS[w][0]}: code sequence differs from the "
                "General Ward master list")

    meta_cols = ("sr", "description", "speciality", "tier", "facility")
    source_files = {
        w: {"file": MASTER_WORKBOOKS[w][0],
            "ward_label": MASTER_WORKBOOKS[w][1],
            "sha256": sha256_file(ROOT / MASTER_WORKBOOKS[w][0]),
            "record_count": len(ward_data[w])}
        for w in MASTER_WORKBOOKS
    }
    source_label = " | ".join(MASTER_WORKBOOKS[w][0] for w in MASTER_WORKBOOKS)

    records = []
    numeric_counts = {WARD_COLUMN[w]: 0 for w in MASTER_WORKBOOKS}
    differing = 0
    review_rows = 0
    for code in codes:
        base = ward_data["general"][code]
        rec = {
            "sr": base["sr"],
            "code": code,
            "description": base["description"],
            "speciality": base["speciality"],
            "tier": base["tier"],
            "facility": base["facility"],
            "source_file": source_label,
            "source_row": base["source_row"],
            "source_rows": {},
        }
        raws = []
        for w in MASTER_WORKBOOKS:
            row = ward_data[w][code]
            for key in meta_cols:
                if row[key] != base[key]:
                    raise ValueError(
                        f"{code}: {key} differs between ward master workbooks")
            col = WARD_COLUMN[w]
            rec[f"{col}_raw"] = row["rate_raw"]
            rec[f"{col}_status"] = row["rate_status"]
            rec[col] = row["rate"]
            rec["source_rows"][w] = row["source_row"]
            raws.append(row["rate_raw"])
            if row["rate"] is not None:
                numeric_counts[col] += 1
        rec["rate_status"] = ("numeric" if all(
            rec[f"{WARD_COLUMN[w]}_status"] == "numeric"
            for w in MASTER_WORKBOOKS) else "review_required")
        if rec["rate_status"] != "numeric":
            review_rows += 1
        if len(set(raws)) > 1:
            differing += 1
        records.append(rec)

    payload = {
        "scheme": "cghs",
        "source_type": "xlsx_master_ward_rate_lists",
        "source_file": source_label,
        "source_files": source_files,
        # Deterministic provenance: newest source workbook ZIP timestamp, so
        # repeated imports of unchanged workbooks are byte-identical.
        "imported_at": _dt.datetime(
            *max(
                max(i.date_time for i in zipfile.ZipFile(ROOT / name).infolist())
                for name, _, _ in MASTER_WORKBOOKS.values()
            ), tzinfo=_dt.timezone.utc).isoformat(),
        "record_count": len(records),
        "rate_columns": list(WARD_COLUMN.values()),
        "ward_column_map": {
            "general": WARD_COLUMN["general"],
            "semi": WARD_COLUMN["semi_private"],
            "semi_private": WARD_COLUMN["semi_private"],
            "private": WARD_COLUMN["private"],
        },
        "rate_source": "direct_master_ward_rates",
        "numeric_rate_counts": numeric_counts,
        "review_required_rows": review_rows,
        "ward_differing_rate_rows": differing,
        "records": records,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    # Write exact UTF-8/LF bytes: text-mode write_text() would emit CRLF on
    # Windows and change the byte-for-byte catalogue checksum.
    OUT_JSON.write_bytes(
        json.dumps(payload, indent=1, ensure_ascii=False).encode("utf-8"))
    return payload


if __name__ == "__main__":
    result = import_catalogue()
    print(f"imported {result['record_count']} CGHS records from 3 ward master "
          f"workbooks -> {OUT_JSON}")
    print("numeric rates:", result["numeric_rate_counts"])
    print("ward-differing rate rows:", result["ward_differing_rate_rows"])
    print("review-required rows:", result["review_required_rows"])
    print("direct master ward rates only")
    sys.exit(0)
