"""Clearly labelled SYNTHETIC adversarial PDF fixtures for Phase 3.1.

Every PDF generated here carries the label
``SYNTHETIC TEST FIXTURE — NOT A REAL HOSPITAL BILL`` and contains only
fabricated identifiers, amounts and descriptions. No OCR is used or claimed.
"""
from __future__ import annotations

import hashlib
import struct

from fpdf import FPDF

from app.pdfgen import FONT, FONT_DIR

LABEL = "SYNTHETIC TEST FIXTURE — NOT A REAL HOSPITAL BILL"


class AdversarialDoc(FPDF):
    def __init__(self, pages: int = 1):
        super().__init__(format="A4", unit="mm")
        self.set_margins(10, 10, 10)
        self.set_auto_page_break(False)
        for style, fname in (("", "DejaVuSans.ttf"), ("B", "DejaVuSans-Bold.ttf")):
            self.add_font(FONT, style, f"{FONT_DIR}/{fname}")
        self.set_font(FONT, "", 8)
        self.add_page()
        for _ in range(pages - 1):
            self.add_page()

    def footer(self):
        self.set_y(-12)
        self.set_font(FONT, "", 7)
        self.cell(0, 4, f"{LABEL}  |  Page {self.page_no}", align="C")

    def put(self, x: float, y: float, text: str, w: float = 180,
            bold: bool = False, size: float = 7.5):
        self.set_xy(x, y)
        self.set_font(FONT, "B" if bold else "", size)
        self.cell(w, 4.5, text)


def header_pdf(lines: list[str]) -> bytes:
    d = AdversarialDoc()
    for i, line in enumerate(lines):
        d.put(15, 26 + i * 7, line)
    return d.output()


def multiline_description_pdf() -> bytes:
    d = AdversarialDoc()
    d.put(15, 26, "Name : SYNTHETIC MULTILINE TEST")
    d.put(15, 50, "Ward Charges (999311)")
    d.put(15, 58, "1 WC001 Per Day Ward charges including nursing care and")
    d.put(15, 62, "linen for general ward accommodation 2 1500.00 3000.00")
    d.put(15, 75, "2 WC001 Another Ward Charge line 1 1500.00 1500.00")
    return d.output()


def wrapped_or_missing_amount_pdf(*, wrapped: bool) -> bytes:
    d = AdversarialDoc()
    d.put(15, 26, "Name : SYNTHETIC AMOUNT TEST")
    d.put(15, 50, "Consultation (999311)" if wrapped else "Ward Charges (999311)")
    if wrapped:
        d.put(15, 58, "1 CN002 Consultation for Inpatients 2 350.00")
        d.put(15, 62, "700.00")
    else:
        d.put(15, 58, "1 WC001 Ward charges per day 2 1500.00")
    return d.output()


def hyphen_code_decimal_pdf() -> bytes:
    d = AdversarialDoc()
    d.put(15, 26, "Name : SYNTHETIC CODE TEST")
    d.put(15, 50, "Pharmacy (999311)")
    d.put(15, 58, "1 SYN-TAB Synthetic Tablet 10 12.50 125.00")
    d.put(15, 66, "2  Uncoded Consultation Visit 0.5 100.25 50.13")
    return d.output()


def pipe_table_pdf() -> bytes:
    """Deliberately unsupported pipe-delimited layout — must warn, not guess."""
    d = AdversarialDoc()
    d.put(15, 26, "Name : SYNTHETIC PIPE TABLE")
    d.put(15, 40, "Bill No : SYN-PIPE-001")
    d.put(15, 60, "S.No | Particulars | Qty | Rate | Amount")
    d.put(15, 70, "1 | ICU Bed Charges | 1 | 5000.00 | 5000.00")
    d.add_page()
    d.put(15, 25, "Name : SYNTHETIC PIPE TABLE  Bill No : SYN-PIPE-001")
    d.put(15, 40, "2 | Consultation for Inpatients | 1 | 350.00 | 350.00")
    return d.output()


def _rc4(key: bytes, data: bytes) -> bytes:
    s = list(range(256))
    j = 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) & 255
        s[i], s[j] = s[j], s[i]
    out = []
    i = j = 0
    for c in data:
        i = (i + 1) & 255
        j = (j + s[i]) & 255
        s[i], s[j] = s[j], s[i]
        out.append(c ^ s[(s[i] + s[j]) & 255])
    return bytes(out)


def password_protected_pdf() -> bytes:
    """Minimal synthetic R2/RC4 password-protected PDF (no patient data)."""
    pad = bytes([0x28, 0xBF, 0x4E, 0x5E, 0x4E, 0x75, 0x8A, 0x41, 0x64, 0x00,
                 0x4E, 0x56, 0xFF, 0xFA, 0x01, 0x08, 0x2E, 0x2E, 0x00, 0xB6,
                 0xD0, 0x68, 0x3E, 0x80, 0x2F, 0x0C, 0xA9, 0xFE, 0x64, 0x53,
                 0x69, 0x7A])
    def p(s: bytes) -> bytes:
        return (s + pad)[:32]
    user, owner, perm = b"synthetic-password", b"synthetic-owner", -4
    o = _rc4(hashlib.md5(p(owner)).digest()[:5], p(user))
    fid = bytes(range(16))
    u = _rc4(hashlib.md5(p(user) + o + struct.pack("<i", perm) + fid).digest()[:5], p(b""))
    stream = b"BT /F1 12 Tf 50 750 Td (SYNTHETIC PROTECTED FIXTURE) Tj ET"
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj",
        b"4 0 obj << /Length " + str(len(stream)).encode() +
        b" >> stream\n" + stream + b"\nendstream endobj",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj",
        f"6 0 obj << /Filter /Standard /V 1 /R 2 /O <{o.hex()}> "
        f"/U <{u.hex()}> /P {perm} >> endobj".encode(),
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offs = []
    for obj in objs:
        offs.append(len(pdf))
        pdf += obj + b"\n"
    xref = len(pdf)
    pdf += f"xref\n0 {len(offs)+1}\n0000000000 65535 f \n".encode()
    for off in offs:
        pdf += f"{off:010d} 00000 n \n".encode()
    pdf += (f"trailer << /Size {len(offs)+1} /Root 1 0 R /Encrypt 6 0 R "
            f"/ID [<{fid.hex()}> <{fid.hex()}>] >>\nstartxref\n{xref}\n%%EOF\n").encode()
    return bytes(pdf)
