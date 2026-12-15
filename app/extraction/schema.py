"""Phase 9.6 — universal patient/bill information schema (Section 1).

Exactly eleven primary fields are extracted and displayed:

 1. patient_name  2. age  3. sex  4. bill_number  5. bpl
 6. ip_number     7. uhid 8. doctor
 9. doa (date + admission time)   10. dod (date + discharge time)
 11. bill_date

Field rules enforced here:

* DOA and DOD are separate fields — a discharge value never lands in DOA
  (and vice versa); each keeps its own date and time parts.
* Bill Date is extracted independently and is NEVER substituted from DOD
  — when it is not printed it stays blank with an explicit note.
* IP Number and UHID are distinct identifiers.
* BPL status and BPL number are kept as separate parts when printed.
* A patient name is never taken from an attendant / relative / payer /
  doctor label (relation labels are excluded by construction).
* Every record keeps raw + normalized value, page, context evidence,
  method, confidence, review flag and any competing alternatives.
* Missing fields are blank — never fabricated.

Label matching is alias-driven from the centralized configuration
(``config.field_aliases``) so different hospitals' label spellings are
supported without code changes.
"""
from __future__ import annotations

import re
from typing import Optional

from .config import ExtractionConfig, default_config
from .layout import cluster_lines, join_line, page_words
from .models import ExtractedValue

__all__ = [
    "PRIMARY_FIELDS", "PRIMARY_LABELS", "extract_primary_fields",
    "scan_primary_lines", "normalize_date", "normalize_time",
    "split_datetime",
]

# Ordered canonical keys (the standard bill renders exactly these).
PRIMARY_FIELDS = [
    "patient_name", "age", "sex", "bill_number", "bpl",
    "ip_number", "uhid", "doctor", "doa", "dod", "bill_date",
]

PRIMARY_LABELS = {
    "patient_name": "Patient Name",
    "age": "Age",
    "sex": "Sex",
    "bill_number": "Original Hospital Bill Number",
    "bpl": "BPL Status / Number",
    "ip_number": "IP Number",
    "uhid": "UHID / Hospital Unique ID",
    "doctor": "Treating / Consulting Doctor",
    "doa": "DOA — Date of Admission + time",
    "dod": "DOD — Date of Discharge + time",
    "bill_date": "Bill Date",
}

# Existing header-walk keys (Phase 2 Apollo extraction) -> primary keys.
_HEADER_SOURCES = {
    "patient_name": ("patient", "patient_name"),
    "age": ("patient", "age"),
    "sex": ("patient", "sex"),
    "bill_number": ("bill", "bill_number"),
    "ip_number": ("patient", "ip_number"),
    "uhid": ("patient", "uhid"),
    "doctor": ("patient", "doctor"),
    "doa": ("bill", "admission_datetime"),
    "dod": ("bill", "discharge_datetime"),
    "bill_date": ("bill", "bill_date"),
    # bpl: no Apollo header label — always found via the generic scan.
}

# Relation/attendant labels are NEVER patient-name sources.
_RELATION_RE = re.compile(
    r"\b(?:father|guardian|spouse|mother|attendant|relative|payer|employer"
    r"|contact|phone|mobile|address)\b", re.IGNORECASE)

_DATE_RE = re.compile(
    r"(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{1,2}-\d{1,2}"
    r"|\d{1,2}[-\s][A-Za-z]{3,9}[-\s]\d{4})")
_TIME_RE = re.compile(
    r"\b(\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AaPp][Mm])?)\b")
_AGE_YEARS_RE = re.compile(r"^\s*(\d{1,3})\s*(?:y|yr|yrs|year|years)\b",
                           re.IGNORECASE)
_AGE_PLAIN_RE = re.compile(r"^\s*(\d{1,3})\s*$")


def normalize_date(raw: str, cfg: Optional[ExtractionConfig] = None
                   ) -> Optional[str]:
    """Printed date -> ISO ``YYYY-MM-DD`` (None when unparseable)."""
    cfg = cfg or default_config()
    text = (raw or "").strip()
    if not text:
        return None
    m = _DATE_RE.search(text)
    if not m:
        return None
    token = m.group(1)
    for fmt in cfg.date_formats.date_formats:
        try:
            from datetime import datetime
            return datetime.strptime(token, fmt).strftime(
                cfg.date_formats.output_date)
        except ValueError:
            continue
    # month-name formats that strptime already covers fail above; give up
    return None


def normalize_time(raw: str, cfg: Optional[ExtractionConfig] = None
                   ) -> Optional[str]:
    """Printed time -> 24h ``HH:MM`` (None when unparseable)."""
    cfg = cfg or default_config()
    m = _TIME_RE.search(raw or "")
    if not m:
        return None
    token = m.group(1).strip()
    from datetime import datetime
    for fmt in cfg.date_formats.time_formats:
        try:
            return datetime.strptime(token, fmt).strftime(
                cfg.date_formats.output_time)
        except ValueError:
            continue
    return None


def split_datetime(raw: str, cfg: Optional[ExtractionConfig] = None
                   ) -> dict:
    """Split a printed DOA/DOD string into date + time parts (both may
    be None — nothing is invented)."""
    cfg = cfg or default_config()
    return {
        "date": normalize_date(raw, cfg),
        "time": normalize_time(raw, cfg),
    }


def _compile_aliases(cfg: ExtractionConfig) -> dict:
    """field -> [(compiled, pattern, priority)] — priority = index in the
    configured alias list (earlier = more specific)."""
    out: dict = {}
    for field, patterns in cfg.field_aliases.__dict__.items():
        compiled = []
        for prio, pat in enumerate(patterns):
            try:
                compiled.append((re.compile(r"\b(?:" + pat + r")\b",
                                            re.IGNORECASE), pat, prio))
            except re.error:
                continue
        out[field] = compiled
    return out


def _find_label_matches(text: str, aliases: dict) -> list:
    """All (start, end, field, prio) label matches in one line. Longer /
    more specific spans win over contained ones (so 'Discharge Date'
    beats the bare 'date' alias, and 'BPL No' beats 'bpl')."""
    hits = []
    for field, compiled in aliases.items():
        for rx, _pat, prio in compiled:
            for m in rx.finditer(text):
                hits.append([m.start(), m.end(), field, prio])
    # contained-span elimination: keep a hit only if no other hit starts
    # strictly earlier and ends strictly later (i.e. strictly covers it)
    kept = []
    for h in hits:
        covered = any(o is not h and o[0] <= h[0] and o[1] >= h[1]
                      and (o[1] - o[0]) > (h[1] - h[0]) for o in hits)
        if not covered:
            kept.append(h)
    kept.sort(key=lambda h: (h[0], -(h[1] - h[0]), h[3]))
    # drop overlapping-but-not-contained duplicates (same start): keep the
    # longer one
    final = []
    for h in kept:
        if final and h[0] < final[-1][1]:
            if (h[1] - h[0]) > (final[-1][1] - final[-1][0]):
                final[-1] = h
            continue
        final.append(h)
    return final


def scan_primary_lines(lines: list, page: int = 1,
                       cfg: Optional[ExtractionConfig] = None) -> dict:
    """Label/value scan over joined visual lines (pure function).

    Returns field -> ExtractedValue for every primary field found, with
    alternatives flagged when the page shows competing values.
    """
    cfg = cfg or default_config()
    aliases = _compile_aliases(cfg)
    hits_by_field: dict = {}
    for text in lines:
        if not text:
            continue
        matches = _find_label_matches(text, aliases)
        for i, (start, end, field, _prio) in enumerate(matches):
            # value = between this label and the next label on the line
            seg_end = matches[i + 1][0] if i + 1 < len(matches) else len(text)
            value = text[end:seg_end]
            value = value.lstrip(" \t:;-–—").strip()
            value = value.rstrip(" :;-–—").strip()
            if not value:
                continue
            # never take a name from a relation/attendant/payer label line
            if field == "patient_name" and _RELATION_RE.search(text[:start]):
                continue
            hits_by_field.setdefault(field, []).append(
                (value, f"{text[start:seg_end].strip()[:90]}"))

    found: dict = {}
    for field, hits in hits_by_field.items():
        if field == "bpl":
            # status and number are SEPARATE parts of one field — repeated
            # 'BPL Status' / 'BPL No' labels merge, never compete.
            combined = " / ".join(v for v, _ in hits)
            rec = _record(field, combined, page=page,
                          context=" | ".join(c for _, c in hits),
                          method="line_scan", cfg=cfg)
            found[field] = rec
            continue
        raw0, ctx0 = hits[0]
        rec = _record(field, raw0, page=page, context=ctx0,
                      method="line_scan", cfg=cfg)
        for extra, _ctx in hits[1:]:
            if extra and extra != rec.raw and extra not in rec.alternatives:
                rec.alternatives.append(extra)
                rec.review = True
                rec.note = (rec.note + " | " if rec.note else "") + \
                    "multiple candidate values — confirm with reviewer"
        found[field] = rec
    return found


def _record(field: str, raw: str, *, page: Optional[int], context: str,
            method: str, cfg: ExtractionConfig,
            confidence: str = "high") -> ExtractedValue:
    """Build the canonical record for one primary field with its
    normalized value and field-specific parts."""
    raw = (raw or "").strip()
    parts: dict = {}
    note = ""
    value: Optional[str] = raw or None
    review = not bool(raw)

    if field in ("doa", "dod"):
        sd = split_datetime(raw, cfg)
        parts = dict(sd)
        if sd["date"] and sd["time"]:
            value = f"{sd['date']} {sd['time']}"
        elif sd["date"]:
            value = sd["date"]
            note = "no time printed with this date"
        elif sd["time"]:
            value = sd["time"]
            note = "time printed without a date"
        else:
            value = raw or None
            note = "date format not recognized — raw kept, confirm"
            review = True
    elif field == "bill_date":
        nd = normalize_date(raw, cfg)
        if nd:
            value = nd
        else:
            value = raw or None
            note = "date format not recognized — raw kept, confirm" if raw else ""
            review = True
    elif field == "age":
        m = _AGE_YEARS_RE.match(raw) or _AGE_PLAIN_RE.match(raw)
        if m:
            value = m.group(1)
            parts = {"years": m.group(1)}
        else:
            value = raw or None
            note = "age format not normalized — raw kept" if raw else ""
            review = bool(raw)
    elif field == "sex":
        low = raw.lower()
        if low in ("m", "male"):
            value = "M"
        elif low in ("f", "female"):
            value = "F"
        elif raw:
            value = raw
            note = "sex value not M/F — raw kept, confirm"
            review = True
    elif field == "bpl":
        # status and number kept independently where printed
        st = re.search(r"\b(yes|no|bpl|above|below)\b", raw, re.IGNORECASE)
        num = re.search(r"\b(\d{3,})\b", raw)
        parts = {
            "status": (st.group(1) if st and st.group(1).lower()
                       in ("yes", "no") else ""),
            "number": num.group(1) if num else "",
        }
        if not parts["status"] and not parts["number"]:
            parts = {"status": "", "number": ""}
    elif field in ("bill_number", "ip_number", "uhid", "doctor",
                   "patient_name"):
        value = raw or None

    if not raw:
        value = None
        note = "not printed on the source bill — left blank (never fabricated)"
        review = True

    return ExtractedValue(
        value=value, raw=raw, page=page, context=context,
        confidence=confidence if raw else "low",
        review=review, note=note, method=method, parts=parts,
    )


def _missing(field: str) -> ExtractedValue:
    return ExtractedValue(
        value=None, raw="", page=None, context="", confidence="low",
        review=True,
        note="not printed on the source bill — left blank (never fabricated)",
        method="missing", parts={},
    )


def extract_primary_fields(page, header_patient: dict, header_bill: dict,
                           cfg: Optional[ExtractionConfig] = None) -> dict:
    """Build the eleven primary field records for page 1.

    Layered strategy: the Phase 2 header label-walk (verified against the
    Apollo bills) supplies values first with high confidence; a generic
    alias scan over the same page fills fields the header walk does not
    know (BPL, alternate label spellings) and surfaces competing
    alternatives. Rules from Section 1 are enforced at merge time.
    """
    cfg = cfg or default_config()

    # --- layer 1: existing header walk (Apollo-verified labels) ---------
    primary: dict = {}
    for key, (group, src) in _HEADER_SOURCES.items():
        source = header_patient if group == "patient" else header_bill
        ev = source.get(src)
        if ev is not None and (ev.raw or ev.value):
            rec = _record(key, ev.raw or ev.value or "", page=ev.page or 1,
                          context=ev.context, method="label_walk",
                          confidence=ev.confidence if ev.confidence
                          in ("high", "medium", "low") else "high",
                          cfg=cfg)
            if ev.review:
                rec.review = True
            primary[key] = rec

    # --- layer 2: generic alias scan over visual lines ------------------
    words = page_words(page)
    lines = [join_line(ws) for _, ws in cluster_lines(words, tol=4.0)]
    scanned = scan_primary_lines(lines, page=1, cfg=cfg)

    for key, rec in scanned.items():
        if key not in primary:
            primary[key] = rec
            continue
        have = primary[key]
        if not (have.raw and rec.raw and have.raw != rec.raw):
            continue
        if rec.raw in have.raw:
            # Header walk over-collected (its column rule swept neighbouring
            # labels into the value). The line scan isolated the actual
            # printed value — keep BOTH representations: the isolated value
            # becomes primary, the over-collected raw stays as evidence.
            rec.alternatives = [have.raw] + [
                a for a in have.alternatives if a != have.raw]
            rec.context = have.context or rec.context
            rec.page = have.page or rec.page
            rec.note = ((rec.note + " | ") if rec.note else "") + \
                "header label-walk over-collected; line scan isolated the \
printed value"
            if have.review:
                rec.review = True
            primary[key] = rec
        else:
            if rec.raw not in have.alternatives:
                have.alternatives.append(rec.raw)
            have.review = True
            have.note = (have.note + " | " if have.note else "") + \
                "competing label match — confirm with reviewer"

    # --- Section 1 rules -------------------------------------------------
    # Bill Date is independent: never filled from DOD (or anything else).
    bd = primary.get("bill_date")
    if bd is None or not bd.value:
        primary["bill_date"] = _missing("bill_date")
        primary["bill_date"].note = (
            "not printed on the source bill — NEVER substituted from DOD "
            "(left blank)")

    # DOA/DOD stay separate fields with their own date/time parts.
    for key in ("doa", "dod"):
        if key not in primary:
            primary[key] = _missing(key)

    # Everything else missing -> explicit blank record.
    for key in PRIMARY_FIELDS:
        if key not in primary:
            primary[key] = _missing(key)

    # IP Number and UHID are separate identifiers: identical values are
    # suspicious (copy/paste on source) — flag, never merge.
    ip, uhid = primary.get("ip_number"), primary.get("uhid")
    if ip and uhid and ip.value and ip.value == uhid.value:
        ip.review = True
        uhid.review = True
        note = "IP Number and UHID print the same value — confirm both"
        ip.note = (ip.note + " | " if ip.note else "") + note
        uhid.note = (uhid.note + " | " if uhid.note else "") + note

    return {k: primary[k] for k in PRIMARY_FIELDS}
