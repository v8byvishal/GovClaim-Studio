"""Clearly labelled SYNTHETIC Railway bill fixture (Phase 9).

NOT a real Railway hospital document: no Railway bill, portal sample or
rate list was ever supplied to this project (see PROJECT_INPUT_AUDIT).
This generator produces a small two-page PDF that exercises the shared
extraction pipeline end-to-end with Railway scheme labelling:

  page 1 — header labels, department summary, payer + patient department
           rows at the fixed column windows, printed section totals;
  page 2 — financial summary (Service Amount … Deposit / To Pay).

Every page carries a visible synthetic marker. Amounts are internally
consistent so the reconciliation produces zero warnings (verified in
tests/test_integration_railway.py).

Distributable: contains no patient-identifying content at all.
"""
from __future__ import annotations

import io

from fpdf import FPDF

SYNTHETIC_MARKERS = (
    "SYNTHETIC RAILWAY FIXTURE - NOT A REAL RAILWAY DOCUMENT",
    "SYNTHETIC RAILWAY FINANCE PAGE - NOT A REAL RAILWAY DOCUMENT",
    "SYNTHETIC RAILWAY PATIENT",
)

PATIENT_NAME = "SYNTHETIC RAILWAY PATIENT"
BILL_NUMBER = "RW-SYN-0001"


def build_railway_fixture_pdf() -> bytes:
    """Build the synthetic Railway fixture and return raw PDF bytes."""
    pdf = FPDF(format="A4", unit="pt")
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()
    pdf.set_font("Helvetica", "", 9)

    # ---- page-1 header (must sit at top <= 295 for header extraction) --
    left = [
        f"Name : {PATIENT_NAME}",
        "Age : 40",
        "Sex : M",
        "Address : SYNTHETIC ADDRESS LINE 1, INDORE",
        "Doctor Name : DR. SYNTHETIC",
        "Ward Name : SYNTHETIC WARD",
        "Billing Type : RAILWAY SYNTHETIC",
    ]
    right = [
        "UHID : RW-SYN-0001",
        "IP Number : RW-SYN-IP-01",
        f"Bill No : {BILL_NUMBER}",
        "Date : 01-Dec-2026",
        "Admission Date : 28-Nov-2026",
        "Discharge Date : 01-Dec-2026",
        "Speciality : SYNTHETIC",
        "Bed No : S-01",
    ]
    y0 = 46.0
    for i in range(max(len(left), len(right))):
        if i < len(left):
            pdf.set_xy(30, y0 + i * 13)
            pdf.cell(300, 12, left[i])
        if i < len(right):
            pdf.set_xy(350, y0 + i * 13)
            pdf.cell(220, 12, right[i])

    # ---- page-1 summary + departments (below the header window) -------
    y = 310.0
    pdf.set_xy(100, y)
    pdf.cell(400, 12, "1 OP Pharmacy (654321) 250.00")
    pdf.set_xy(100, y + 13)
    pdf.cell(400, 12, "2 IP Pharmacy (123456) 750.00")
    y += 13 * 2 + 10

    def dept_header(name: str, code: str, yy: float) -> float:
        pdf.set_xy(75, yy)
        pdf.cell(300, 12, f"{name} ({code})")
        return yy + 16

    def row(sl, code, name, qty, tariff, amount, yy):
        pdf.set_xy(20, yy);  pdf.cell(22, 12, str(sl))
        pdf.set_xy(42, yy);  pdf.cell(33, 12, str(code))
        pdf.set_xy(78, yy);  pdf.cell(136, 12, name)
        pdf.set_xy(380, yy); pdf.cell(60, 12, str(qty))
        pdf.set_xy(450, yy); pdf.cell(60, 12, tariff)
        pdf.set_xy(520, yy); pdf.cell(70, 12, amount)
        return yy + 14

    def line(text, yy, x=380):
        pdf.set_xy(x, yy)
        pdf.cell(220, 12, text)
        return yy + 14

    # payer section first (the extractor's default section is payer)
    y = line("Payer Payable", y, x=75)
    y = dept_header("OP Pharmacy", "654321", y)
    y = row(1, "200201", "SYNTHETIC PHARMACY ITEM", 1, "250.00", "250.00", y)
    y = line("Dept Sub Total : 250.00", y)
    y = line("Dept Total : 250.00", y)
    y = line("Payer Payable Total : 250.00", y, x=75)

    # patient section (switches on the exact marker line)
    y += 6
    y = line("Patient Payable", y, x=75)
    y = dept_header("IP Pharmacy", "123456", y)
    y = row(1, "100101", "SYNTHETIC ROOM CHARGES", 1, "500.00", "500.00", y)
    y = row(2, "100102", "SYNTHETIC INVESTIGATION", 2, "125.00", "250.00", y)
    y = line("Dept Sub Total : 750.00", y)
    y = line("Dept Total : 750.00", y)
    y = line("Patient Payable Total : 750.00", y, x=75)
    y = line("Grand Total : 1,000.00", y, x=75)

    pdf.set_xy(30, 810)
    pdf.cell(300, 12, SYNTHETIC_MARKERS[0])
    pdf.set_xy(480, 810)
    pdf.cell(80, 12, "Page 1 of 2")

    # ---- page 2: financial summary (parsed from pages[1] only) --------
    pdf.add_page()
    pdf.set_font("Helvetica", "", 9)
    fy = 60.0
    for text in (
        "Service Amount 1,000.00",
        "Total Discount 0.00",
        "Service Amount After Discount (Bill of Supply) 1,000.00",
        "Tax Invoice : 1,000.00",
        "Total Payable Amount 1,000.00",
        f"Bill of Supply : {BILL_NUMBER} 1,000.00",
        "Amount in words : RUPEES ONE THOUSAND ONLY",
        "Deposit (Cash:500.00, NonCash:250.00) 750.00",
        "To Pay (Cash:500.00, NonCash:250.00) 750.00",
    ):
        pdf.set_xy(75, fy)
        pdf.cell(400, 12, text)
        fy += 16
    pdf.set_xy(30, 810)
    pdf.cell(400, 12, SYNTHETIC_MARKERS[1])
    pdf.set_xy(480, 810)
    pdf.cell(80, 12, "Page 2 of 2")

    out = pdf.output()
    return bytes(out) if not isinstance(out, bytes) else out


def fixture_bytes() -> io.BytesIO:
    """Convenience wrapper: BytesIO over the fixture (extract_bill accepts it)."""
    return io.BytesIO(build_railway_fixture_pdf())
