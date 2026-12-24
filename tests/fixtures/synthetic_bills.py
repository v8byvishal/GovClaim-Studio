"""Clearly labelled SYNTHETIC hospital-bill PDF fixtures for Phase 3 tests.

These are generated in memory with fpdf2 and contain no real patient data.
They are test fixtures only — not universal hospital-format proof.
"""
from __future__ import annotations

import io

from fpdf import FPDF

from app.pdfgen import FONT, FONT_DIR

LABEL = "SYNTHETIC TEST FIXTURE — NOT A REAL HOSPITAL BILL"


class _Doc(FPDF):
    def __init__(self):
        super().__init__(format="A4", unit="mm")
        self.set_margins(12, 12, 12)
        self.set_auto_page_break(False)
        for style, fname in (("", "DejaVuSans.ttf"),
                             ("B", "DejaVuSans-Bold.ttf")):
            self.add_font(FONT, style, f"{FONT_DIR}/{fname}")
        self.set_font(FONT, "", 8)

    def footer(self):
        self.set_y(-12)
        self.set_font(FONT, "", 7)
        self.cell(0, 4, f"{LABEL}  |  Page {self.page_no} of 3", align="C")

    def put(self, x: float, y: float, text: str, w: float = 40, bold: bool = False):
        self.set_xy(x, y)
        self.set_font(FONT, "B" if bold else "", 7.5)
        self.cell(w, 4.5, text)


def _header_labels(doc: _Doc, *, include_bpl: bool = True,
                   include_times: bool = True, patient: str = "SYNTHETIC PATIENT"):
    doc.set_font(FONT, "", 8)
    doc.put(15, 28, "Name : " + patient, 110)
    doc.put(15, 36, "Age : 62Yr 3Mth", 60)
    doc.put(100, 36, "Sex : Male", 60)
    doc.put(15, 44, "UHID : SYN-UHID-9001", 110)
    doc.put(15, 52, "IP Number : SYN-IP-7001", 110)
    doc.put(15, 60, "Bill No : SYN/BILL/0001", 110)
    doc.put(15, 68, "Admission Date : 01-Jan-2026 "
            + ("10:30 AM" if include_times else ""), 130)
    doc.put(15, 76, "Discharge Date : 05-Jan-2026 "
            + ("11:45 AM" if include_times else ""), 130)
    doc.put(15, 84, "Date : 05-Jan-2026 Time : 12:15 PM", 130)
    doc.put(15, 92, "Doctor Name : SYNTHETIC DOCTOR", 130)
    if include_bpl:
        doc.put(15, 100, "Billing Type : BPL", 130)
    doc.put(15, 108, "Ward Name : GENERAL WARD", 130)
    doc.put(15, 116, "Address : SYNTHETIC ADDRESS LINE 1", 130)
    doc.put(15, 128, "In Patient Bill - Bill of Supply", 130, bold=True)


def _page1_summary(doc: _Doc):
    doc.put(15, 145, "1  ICU (999311) 10,800.00", 120)
    doc.put(15, 153, "2  Pharmacy (999311) 25.00", 120)
    doc.put(15, 161, "3  Consultation (999311) 350.00", 120)
    doc.put(15, 169, "4  Laboratory (999311) 90.00", 120)


def _apollo_dept_row(doc: _Doc, y: float, sl: str, code: str, name: str,
                     qty: str, rate: str, amount: str, alias: str = ""):
    # Column x positions align with app/extraction/layout.WINDOWS
    doc.put(19, y, sl, 18)
    doc.put(42, y, code, 30)
    doc.put(77, y, name, 135)
    if alias:
        doc.put(218, y, alias, 26)
    doc.put(380, y, qty, 60)
    doc.put(450, y, rate, 40)
    doc.put(522, y, amount, 55)


def apollo_like_pdf(*, include_bpl: bool = True, include_times: bool = True,
                    duplicate_row: bool = False, multiline: bool = False) -> bytes:
    """3-page Apollo-style layout reused from Phase 2 parser."""
    doc = _Doc()
    doc.add_page()
    _header_labels(doc, include_bpl=include_bpl, include_times=include_times)
    _page1_summary(doc)

    doc.add_page()
    doc.put(15, 20, "Name : SYNTHETIC PATIENT IP No : SYN-IP-7001 "
                    "Bill No : SYN/BILL/0001", 180)  # repeated header
    doc.put(15, 30, "ICU (999311)", 100, bold=True)
    _apollo_dept_row(doc, 40, "1", "76085",
                     "ICU/CCU/PICU/MICU/HDU (For all categories of ward entitlement)",
                     "2", "5400.00", "10800.00", "CC001")
    if multiline:
        doc.put(77, 44.5, "(inclusive of Room Rent) SYNTHETIC CONTINUATION", 130)
    doc.put(15, 55, "Dept Total 10,800.00", 100)
    doc.put(15, 65, "Consultation (999311)", 100, bold=True)
    _apollo_dept_row(doc, 75, "1", "76086", "Consultation for Inpatients",
                     "1", "350.00", "350.00", "CN002")
    doc.put(15, 90, "Dept Total 350.00", 100)
    doc.put(15, 100, "Patient Payable", 100, bold=True)
    doc.put(15, 110, "Pharmacy (999311)", 100, bold=True)
    _apollo_dept_row(doc, 120, "1", "76087", "SYNTHETIC TABLET 500MG",
                     "10", "2.50", "25.00", "")
    doc.put(15, 135, "Dept Total 25.00", 100)
    doc.put(15, 145, "Patient Payable Total 25.00", 100)

    doc.add_page()
    doc.put(15, 20, "Name : SYNTHETIC PATIENT IP No : SYN-IP-7001 "
                    "Bill No : SYN/BILL/0001", 180)  # repeated header
    doc.put(15, 30, "Laboratory (999311)", 100, bold=True)
    _apollo_dept_row(doc, 40, "1", "76088", "Urine Routine- pH, Specific Gravity",
                     "1", "90.00", "90.00", "LB001")
    if duplicate_row:
        _apollo_dept_row(doc, 50, "1", "76088", "Urine Routine- pH, Specific Gravity",
                         "1", "90.00", "90.00", "LB001")
    doc.put(15, 65, "Dept Total 90.00", 100)
    doc.put(15, 80, "Payer Payable Total 11,240.00", 100)
    doc.put(15, 95, "Grand Total 11,265.00", 100)
    return doc.output()


def generic_layout_pdf(*, patient: str = "SYNTHETIC GENERIC PATIENT") -> bytes:
    """2-page different column layout (simple whitespace table)."""
    doc = _Doc()
    doc.add_page()
    put = lambda y, t: (doc.set_xy(15, y), doc.cell(180, 4.5, t))
    put(26, "SYNTHETIC GENERIC LAYOUT — NOT A REAL HOSPITAL BILL")
    put(36, "Name : " + patient)
    put(44, "Age : 45Y   Sex : Female")
    put(52, "Bill No : SYN-GEN/0002   UHID : SYN-GEN-UHID")
    put(60, "IP No : SYN-GEN-IP")
    put(68, "Doctor Name : SYNTHETIC CONSULTANT")
    put(76, "Admission Date : 10-Feb-2026 09:15 AM")
    put(84, "Discharge Date : 12-Feb-2026 04:30 PM")
    put(92, "Date : 12-Feb-2026")
    put(100, "Billing Type : BPL")
    put(120, "Ward Charges (999311) 3,000.00")
    put(128, "Pharmacy (999311) 125.00")

    doc.add_page()
    put(20, "Name : " + patient + "   Bill No : SYN-GEN/0002")  # repeated header
    put(30, "SL Code Description Qty Rate Amount")
    put(36, "Ward Charges (999311)")
    put(42, "1 WC001 Per Day Ward charges 2 1500.00 3000.00")
    put(52, "Consultation (999311)")
    put(58, "2 CN002 Consultation for Inpatients 1 350.00 350.00")
    put(68, "Consumables (999311)")
    put(74, "3 IMOP05 Hydrophobic Foldable IOL Multi Piece")
    put(78, "Single Piece Aspheric 1 500.00 500.00")
    put(90, "Patient Payable")
    put(98, "Pharmacy (999311)")
    put(104, "4 SYN-TAB Synthetic Pharmacy Tablet 10 12.50 125.00")
    put(118, "Page 2 of 2")
    return doc.output()


def scanned_image_only_pdf() -> bytes:
    """Image-only PDF with NO text layer — proves no OCR is claimed."""
    doc = _Doc()
    doc.add_page()
    doc.set_xy(20, 40)
    doc.rect(20, 40, 120, 60, style="F")
    return doc.output()


def invalid_pdf() -> bytes:
    return b"%PDF-1.4\nSYNTHETIC CORRUPTED CONTENT\n"
