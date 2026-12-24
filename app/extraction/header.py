"""Patient / bill header extraction (page 1).

Strategy: barcode layer removed, words clustered into visual lines, then a
label-walk: every known label claims the words between itself and the next
label (column-aware ordering by cluster then x). Multi-line values (Address)
are captured because value words flow until the next label appears.
"""
from __future__ import annotations

import re
from typing import Optional

from .layout import page_words, cluster_lines, join_line
from .models import ExtractedValue, ExtractedWarning

__all__ = ["extract_header", "HEADER_LABELS"]

# (regex over consecutive words joined with spaces, field name)
HEADER_LABELS = [
    (r"bill\s*to\(1\)\s*:", "bill_to"),
    (r"age\s*:", "age"),
    (r"sex\s*:", "sex"),
    (r"uhid(?:\s*(?:no\.?|number))?\s*:", "uhid"),
    (r"(?:ip|ipd)\s*(?:number|no\.?)\s*:", "ip_number"),
    (r"bill\s*(?:number|no\.?)\s*:", "bill_number"),
    (r"date\s*:", "bill_date_time"),
    (r"admission\s*date\s*:", "admission_datetime"),
    (r"discharge\s*date\s*:", "discharge_datetime"),
    (r"authorization\s*no\s*:", "authorization_no"),
    (r"reference\s*no\s*:", "reference_no"),
    (r"^\s*name\s*:", "patient_name"),
    (r"(?:father|guardian|spouse)\s*name\s*:", "relation"),
    (r"(?:father|guardian|spouse)\s*:", "relation"),      # 'Guardian : SASHANK'
    (r"relation\b", "relation"),                          # 'Relation / Guardian ... :'
    (r"address(?:\s+name)?\s*:", "address"),
    (r"pan\s*number\s*:", "pan_number"),
    (r"doctor(?:s)?(?:\s*name)?\s*:", "doctor"),
    (r"speciality\s*:", "speciality"),
    (r"ward\s*(?:name)?\s*:", "ward_name"),
    (r"bed\s*(?:no\.?|number)?\s*:", "bed_no"),
    (r"(?:billing\s*type|bpl(?:\s*/\s*apl)?(?:\s*status)?)\s*:", "billing_type"),
    (r"tpa/corporate\(1\)\s*:", "tpa_corporate"),
    (r"employer\s*name\s*:", "employer_name"),
    (r"gstin\s*:", "gstin"),
    (r"(?:in|out)\s+patient\s+bill", "document_type"),
]
_COMPILED = [(re.compile(p, re.IGNORECASE), f) for p, f in HEADER_LABELS]

# Header region bound: summary table starts around top 300.
HEADER_TOP_MAX = 295.0


def _find_labels(words: list) -> list:
    """Return [(word_index, field, span)] for label matches, non-overlapping."""
    found = []
    i = 0
    n = len(words)
    while i < n:
        best = None
        for span in (1, 2, 3):
            if i + span > n:
                break
            joined = " ".join(w["text"] for w in words[i:i + span])
            for rx, field in _COMPILED:
                if rx.match(joined):
                    if best is None or span < best[2]:
                        best = (i, field, span)
            if best is not None and best[2] == 1:
                break
        if best:
            found.append(best)
            i += best[2]
        else:
            i += 1
    return found


def extract_header(page) -> tuple:
    """Extract header fields from page 1.

    Returns (patient: dict, bill: dict, warnings: list).
    """
    words = [w for w in page_words(page) if w["top"] <= HEADER_TOP_MAX]
    # tol=4.0 keeps each visual label row together (Sex/UHID share a row but
    # their glyph tops differ by up to 3.5pt).
    lines = cluster_lines(words, tol=4.0)
    # Flatten in document order: cluster index, then x.
    flat = [w for _, ws in lines for w in ws]
    labels = _find_labels(flat)

    values: dict = {}
    for idx, (i, field, span) in enumerate(labels):
        start = i + span
        # Column-aware collection: header labels sit in a left block (x<340)
        # and a right block (x>=340). A field's value = same-column words up
        # to the next same-column label — so the Address block keeps its
        # continuation line while the IP Number value stays clean.
        # Exception: the relation value is printed in either column depending
        # on the bill ('Father Name : ... RANI' right, ': Guardian SASHANK'
        # left), so it claims words in both columns until the next label.
        right_col = flat[i]["x0"] >= 340
        end = len(flat)
        for j2, _f2, _s2 in labels[idx + 1:]:
            if field == "relation" or (flat[j2]["x0"] >= 340) == right_col:
                end = j2
                break
        value_words = [
            w for w in flat[start:end]
            if w["text"] != "(E)"
            and (field == "relation" or (w["x0"] >= 340) == right_col)
        ]
        raw = " ".join(w["text"] for w in value_words).strip()
        if field == "relation" and raw:
            if ":" in raw:
                raw = raw.split(":", 1)[1].strip()
            raw = re.sub(r"^[.\s/]+", "", raw).strip()
        context = " ".join(
            f"{flat[i + k]['text']}" for k in range(span)
        ) + " | " + raw[:80]
        values[field] = ExtractedValue(
            value=raw or None,
            raw=raw,
            page=1,
            context=context,
            confidence="high" if raw else "low",
            review=not bool(raw),
            note="" if raw else "label present but no value printed",
        )

    # bill_date_time -> split into date + time (both verbatim substrings)
    bdt = values.pop("bill_date_time", None)
    if bdt and bdt.raw:
        parts = bdt.raw.split("Time")
        date_part = parts[0].rstrip(" :").strip()
        time_part = parts[1].lstrip(" :").strip() if len(parts) > 1 else ""
        values["bill_date"] = ExtractedValue(
            value=date_part or None, raw=date_part, page=1,
            context=bdt.context, confidence="high",
            note="header label printed as 'Date :' (bill print date)",
        )
        values["bill_time"] = ExtractedValue(
            value=time_part or None, raw=time_part, page=1,
            context=bdt.context, confidence="high",
        )

    warnings: list = []
    # Split patient / bill dicts
    bill_fields = {"bill_to", "bill_number", "bill_date", "bill_time",
                   "admission_datetime", "discharge_datetime", "authorization_no",
                   "reference_no", "gstin", "billing_type", "tpa_corporate",
                   "employer_name", "document_type"}
    patient = {k: v for k, v in values.items() if k not in bill_fields}
    bill = {k: v for k, v in values.items() if k in bill_fields}

    # Document title
    for top, ws in lines:
        text = join_line(ws)
        if "In Patient Bill" in text:
            bill["document_type"] = ExtractedValue(
                value=text, raw=text, page=1, context=f"top={top:.1f}")
            break

    # (E) marker on the TPA line — legend: indicates dead patient.
    for top, ws in lines:
        text = join_line(ws)
        if "TPA/Corporate" in text and re.search(r"\(E\)", text):
            tpa = bill.get("tpa_corporate")
            if tpa and tpa.raw:
                cleaned = tpa.raw.replace(" (E)", "").replace("(E)", "").strip()
                tpa.value = cleaned
                tpa.raw = tpa.raw  # keep original raw as printed
                tpa.context = text
                tpa.review = True
                tpa.note = "'(E)' marker present on header line (legend: indicates dead patient)"
            warnings.append(ExtractedWarning(
                code="header_marker_e",
                message="Header carries an '(E)' marker (printed legend: indicates dead patient). "
                        "Not auto-interpreted — confirm with human reviewer.",
                page=1, context=text, severity="info",
            ))
            break

    return patient, bill, warnings
