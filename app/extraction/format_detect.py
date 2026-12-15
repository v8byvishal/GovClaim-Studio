"""Phase 9.6 — multi-hospital format recognition (Section 2).

Format-adaptive, offline analysis of an uploaded bill PDF:

* selectable-text vs scanned/image-based detection (per page),
* dynamic header/footer region detection via repeated lines,
* hospital name detection from DOCUMENT layout only — never from
  patient-identifying information,
* a layout signature (label set + hospital slug) used to look up a
  verified hospital-format profile,
* an explicit ``unfamiliar`` flag when no verified profile exists —
  unfamiliar formats take the general extraction path (they never fail
  merely because the hospital name is unknown).
"""
from __future__ import annotations

import hashlib
import re
from typing import Optional

from .layout import cluster_lines, join_line, page_words

__all__ = [
    "analyze_document", "detect_text_mode", "detect_header_footer",
    "detect_hospital", "layout_signature", "HospitalDocInfo",
]

# Document-identity patterns (hospital names — NOT patient info).
_HOSPITAL_RE = re.compile(
    r"\b(?:HOSPITAL|MEDICAL\s+CENT(?:RE|ER)|MEDICAL\s+COLLEGE"
    r"|NURSING\s+HOME|CLINIC|HEALTHCARE|HEALTH\s+CARE|INSTITUTE"
    r"|SUPER\s+SPECIALITY|MULTI\s+SPECIALITY)\b",
    re.IGNORECASE)

# Regions (fractions of page height) for header/footer scanning.
_HEADER_REGION = 0.12
_FOOTER_REGION = 0.10
_REPEAT_MIN = 2          # a line repeated on >=2 pages is page furniture


class HospitalDocInfo(dict):
    """Document-level hospital identification result."""


def detect_text_mode(pages, min_chars: int = 40) -> dict:
    """Per-page selectable-text reliability + overall document mode."""
    per_page = []
    for i, page in enumerate(pages, start=1):
        text = page.extract_text() or ""
        chars = len(re.sub(r"\s+", "", text))
        per_page.append({"page": i, "chars": chars,
                         "reliable": chars >= min_chars})
    reliable = sum(1 for p in per_page if p["reliable"])
    if reliable == len(per_page):
        mode = "selectable_text"
    elif reliable == 0:
        mode = "image_only"
    else:
        mode = "mixed"
    return {"mode": mode, "pages": per_page,
            "reliable_pages": reliable, "total_pages": len(per_page)}


def _region_lines(page, region: float, top: bool) -> list:
    """Joined visual lines inside the top/bottom region of a page."""
    try:
        height = float(page.height or 0)
    except Exception:
        return []
    if height <= 0:
        return []
    words = page_words(page)
    if top:
        bound = height * region
        words = [w for w in words if w.get("top", 0) <= bound]
    else:
        bound = height * (1.0 - region)
        words = [w for w in words if w.get("top", 0) >= bound]
    if not words:
        return []
    lines = cluster_lines(words, tol=4.0)
    out = []
    for _top, ws in lines:
        text = join_line(ws).strip()
        if text and not re.match(r"^Page\s+\d+", text, re.IGNORECASE):
            out.append(text)
    return out


def detect_header_footer(pages, sample: int = 4) -> dict:
    """Repeated top/bottom lines across pages = page header/footer."""
    head_counts: dict = {}
    foot_counts: dict = {}
    sampled = list(pages[:sample])
    for page in sampled:
        for text in set(_region_lines(page, _HEADER_REGION, top=True)):
            head_counts[text] = head_counts.get(text, 0) + 1
        for text in set(_region_lines(page, _FOOTER_REGION, top=False)):
            foot_counts[text] = foot_counts.get(text, 0) + 1
    headers = sorted(t for t, c in head_counts.items() if c >= _REPEAT_MIN)
    footers = sorted(t for t, c in foot_counts.items() if c >= _REPEAT_MIN)
    return {"headers": headers, "footers": footers,
            "pages_sampled": len(sampled)}


def detect_hospital(pages, filename: str = "",
                    header_footer: Optional[dict] = None) -> HospitalDocInfo:
    """Identify the hospital from document furniture only.

    Uses (in order): repeated footer/header lines, then top-region title
    lines of page 1. NEVER uses patient names, UHIDs, IP numbers or any
    other patient-identifying value.
    """
    hf = header_footer or detect_header_footer(pages)
    candidates = list(hf.get("footers") or []) + list(hf.get("headers") or [])

    def score(text: str) -> int:
        return 1 if _HOSPITAL_RE.search(text) else 0

    best = None
    for text in candidates:
        if score(text) and (best is None or len(text) < len(best)):
            best = text
    method = "repeated_page_furniture" if best else ""
    if best is None and pages:
        for text in _region_lines(pages[0], _HEADER_REGION, top=True):
            if _HOSPITAL_RE.search(text):
                best = text
                method = "page1_title"
                break
    if best is None and filename:
        stem = re.sub(r"\.pdf$", "", filename, flags=re.IGNORECASE)
        if _HOSPITAL_RE.search(stem):
            best = stem.strip()
            method = "filename"
    return HospitalDocInfo(
        value=best or None,
        raw=best or "",
        method=method or "not_detected",
        source="document_layout_only",
    )


def layout_signature(header_fields: list, hospital: str = "") -> str:
    """Layout fingerprint from LABELS + hospital slug only.

    Patient values are never part of the signature — two bills from the
    same hospital layout share a signature regardless of who the patient
    is (Section E.4: no patient info as format identifier).
    """
    labels = sorted({str(f).strip().lower() for f in header_fields if f})
    slug = re.sub(r"[^a-z0-9]+", "-", (hospital or "").lower()).strip("-")
    payload = "|".join(labels) + "||" + slug
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def analyze_document(pages, filename: str = "",
                     header_fields: Optional[list] = None,
                     profile: Optional[dict] = None) -> dict:
    """Full format report for one uploaded document."""
    text_mode = detect_text_mode(pages)
    hf = detect_header_footer(pages)
    doc = detect_hospital(pages, filename, header_footer=hf)
    signature = layout_signature(header_fields or [], doc.get("value") or "")

    if profile:
        path, unfamiliar = "profile", False
    else:
        path, unfamiliar = "general", True

    return {
        "hospital": dict(doc),
        "text_mode": text_mode,
        "header_region": {"lines": hf["headers"]},
        "footer_region": {"lines": hf["footers"]},
        "layout_signature": signature,
        "profile": profile,          # approved profile dict or None
        "path": path,                # 'profile' | 'general'
        "unfamiliar": unfamiliar,    # no verified profile -> general path
        "notes": (
            ["No verified hospital-format profile — using the general "
             "extraction path (unknown formats are supported, not rejected)."]
            if unfamiliar else []),
    }
