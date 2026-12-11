"""Layout-aware text helpers for hospital bill extraction.

The bills mix three text layers: normal Arial text, bold labels, and a
Free3of9 *barcode* layer that overlaps header fields (Phase 0 finding,
confirmed in Phase 2). We drop barcode-font words, then cluster the rest
into visual lines and assign words to fixed column windows.
"""
from __future__ import annotations

import re

__all__ = [
    "BARCODE_FONTS",
    "page_words",
    "cluster_lines",
    "join_line",
    "WINDOWS",
    "window_of",
    "MONEY_RE",
    "is_money",
    "DATE_GROUP_RE",
    "QTY_RE",
    "DISCOUNT_RE",
    "PAGE_FOOTER_RE",
]

BARCODE_FONTS = ("Free3of9", "Barcode")

# Detail-page column windows (x0 ranges), measured in the Phase 0 audit and
# refined in Phase 2 against all five bills (patient-section amounts sit at
# x≈521.7, payer amounts at x≈532).
WINDOWS = [
    ("sl", 18, 40),
    ("code", 40, 75),
    ("name", 75, 215),
    ("alias", 215, 247),
    ("doctor", 247, 305),
    ("start", 305, 348),
    ("end", 348, 375),
    ("qty", 375, 445),
    ("tariff", 445, 495),
    ("discount", 495, 518),
    ("amount", 518, 615),
]

MONEY_RE = re.compile(r"^-?[\d,]+\.\d{2}$")
DATE_GROUP_RE = re.compile(r"^\d{2}-[A-Za-z]{3}-\d{4}$")
QTY_RE = re.compile(r"^[\d,]+(?:\.\d+)?(?:hr|min|hrs|mins)?$", re.IGNORECASE)
DISCOUNT_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
PAGE_FOOTER_RE = re.compile(r"^Page\s+\d+\s+of\s+\d+$")


def page_words(page) -> list:
    """Words on the page with the barcode layer removed."""
    words = page.extract_words(extra_attrs=["fontname"])
    return [w for w in words if not any(f in w.get("fontname", "") for f in BARCODE_FONTS)]


def cluster_lines(words: list, tol: float = 3.0) -> list:
    """Group words into visual lines: (top, [words sorted by x0])."""
    lines: list = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if lines and abs(w["top"] - lines[-1][0]) <= tol:
            lines[-1][1].append(w)
        else:
            lines.append([w["top"], [w]])
    for _, ws in lines:
        ws.sort(key=lambda w: w["x0"])
    return [(top, ws) for top, ws in lines]


def join_line(ws: list) -> str:
    return " ".join(w["text"] for w in ws)


def window_of(x0: float) -> str:
    for name, lo, hi in WINDOWS:
        if lo <= x0 < hi:
            return name
    return "other"


def is_money(text: str) -> bool:
    return bool(MONEY_RE.match(text))
