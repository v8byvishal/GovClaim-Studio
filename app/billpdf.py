"""Compact "FINAL - BILL" PDF renderer for the Phase 2 workspace.

Renders the exact backend-calculated Final Bill structure produced by
``app.bill.build_final_bill``: fixed leading section order, separate
scheme-claimable / patient-payable / unclassified pending totals, and
separate annexures (never double-counted). Uses the bundled DejaVu font
so Unicode rupee symbols and clinical descriptions print cleanly.
"""
from __future__ import annotations

import io
from datetime import datetime, timezone

from fpdf import FPDF

from .pdfgen import FONT, FONT_DIR

__all__ = ["render_bill_pdf"]


class _BillPDF(FPDF):
    def __init__(self, settings: dict):
        super().__init__(format="A4", unit="mm")
        self.st = settings or {}
        self.set_margins(12, 12, 12)
        self.set_auto_page_break(True, margin=16)
        for style, fname in (("", "DejaVuSans.ttf"),
                             ("B", "DejaVuSans-Bold.ttf")):
            self.add_font(FONT, style, f"{FONT_DIR}/{fname}")
        self.set_font(FONT, "", 9)

    def footer(self):
        self.set_y(-13)
        self.set_font(FONT, "", 7.5)
        self.set_text_color(110, 110, 110)
        self.cell(0, 5, "GovClaim Studio  |  DRAFT — PORTAL FORMAT NOT VERIFIED"
                  f"  |  Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
                  align="C")
        self.set_text_color(0, 0, 0)


def _s(value) -> str:
    return "" if value is None else str(value)


def render_bill_pdf(bill: dict, patient: dict | None = None,
                    settings: dict | None = None) -> bytes:
    """Return PDF bytes for a backend-built Final Bill structure."""
    st = settings or {}
    doc = _BillPDF(st)
    doc.add_page()
    top = float(st.get("top") or 12)
    doc.set_y(top)

    patient = patient or {}
    doc.set_font(FONT, "B", 15)
    doc.cell(0, 9, "FINAL - BILL", align="C", new_x="LMARGIN", new_y="NEXT")
    doc.ln(2)

    # Compact patient grid (2 columns), matching the reference print layout.
    fields = [
        ("BILL NO-", patient.get("bill_no") or ""),
        ("DATE:-", patient.get("bill_date") or ""),
        ("Patient Name:-", patient.get("name") or ""),
        ("AGE/SEX :-", " / ".join(x for x in
                                 (patient.get("age") or "",
                                  patient.get("sex") or "") if x)),
        ("D.O.A -", patient.get("doa") or ""),
        ("D.O.D -", patient.get("dod") or ""),
        ("BPL / IP No:-", " / ".join(x for x in
                                    (patient.get("bpl") or "",
                                     patient.get("ip_no") or "") if x)),
        ("UHID / Doctor:-", " / ".join(x for x in
                                      (patient.get("uhid") or "",
                                       patient.get("doctor") or "") if x)),
    ]
    doc.set_font(FONT, "", 8.5)
    for i in range(0, len(fields), 2):
        for j in range(2):
            label, val = fields[i + j]
            doc.cell(93, 5.5, f"{label} {_s(val)}", border=0)
        doc.ln(5.5)
    doc.ln(2)

    if bill.get("status") == "pending_catalogue":
        doc.set_font(FONT, "B", 10)
        doc.multi_cell(0, 6, "RAILWAY — PENDING CATALOGUE: CALCULATIONS DISABLED")
        doc.set_font(FONT, "", 9)
        doc.multi_cell(0, 5, _s(bill.get("note")))
        return doc.output()

    widths = [22, 74, 26, 16, 34]
    headers = ["CGHS CODE", "PARTICULAR", "RATE", "QTY", "TOTAL AMT"]
    aligns = ["L", "L", "R", "R", "R"]

    def _table_head():
        doc.set_font(FONT, "B", 8)
        doc.set_fill_color(235, 238, 238)
        for w, h, a in zip(widths, headers, aligns):
            doc.cell(w, 6.5, h, border=1, align=a, fill=True)
        doc.ln()

    _table_head()
    doc.set_font(FONT, "", 8)
    last_rank = None
    section_titles = bill.get("section_titles") or {}
    for row in bill.get("rows") or []:
        rank = row.get("section_rank", 3)
        if rank != last_rank and section_titles.get(rank) and rank < 3:
            doc.set_font(FONT, "B", 8)
            doc.cell(sum(widths), 5.5, section_titles[rank], border=1,
                     fill=True, new_x="LMARGIN", new_y="NEXT")
            doc.set_font(FONT, "", 8)
        last_rank = rank
        cells = [
            _s(row.get("code")),
            f"{_s(row.get('description')) or 'REVIEW REQUIRED'}"
            f"{' [' + _s(row.get('status')) + ']' if row.get('status') != 'calculated' else ''}",
            _s(row.get("ward_rate")) if row.get("ward_rate") else "REVIEW",
            _s(row.get("qty")),
            _s(row.get("calculated_amount")) if row.get("calculated_amount") else "NO AMOUNT",
        ]
        # Truncate long particular cells so the table never overflows A4.
        max_chars = 56
        if len(cells[1]) > max_chars:
            cells[1] = cells[1][:max_chars - 2] + ".."
        for w, val, a in zip(widths, cells, aligns):
            doc.cell(w, 5.5, val, border=1, align=a)
        doc.ln()

    totals = bill.get("totals") or {}
    doc.ln(3)
    doc.set_font(FONT, "B", 9)
    for label, key in (
        ("Scheme-claimable total (approved CGHS rate × qty)", "scheme_claimable"),
        ("Patient-payable (computed amounts only)", "patient_payable"),
        ("Unclassified / pending amount (not claimable)", "unclassified_pending"),
        ("Bill total (computed amounts only)", "bill_total"),
    ):
        doc.cell(140, 6, label, border=1)
        doc.cell(32, 6, f"RS {_s(totals.get(key))}", border=1, align="R")
        doc.ln()

    if bill.get("warnings"):
        doc.ln(2)
        doc.set_font(FONT, "", 7.5)
        for w in bill["warnings"][:8]:
            doc.multi_cell(0, 4.5, f"* {_s(w)}")

    # Annexures on separate pages — never included in scheme-claimable total.
    for n, ann in enumerate(bill.get("annexures") or [], start=1):
        doc.add_page()
        doc.set_y(top)
        doc.set_font(FONT, "B", 12)
        doc.cell(0, 8, f"Annexure {n} — {_s(ann.get('department'))} "
                f"(separate, not added to scheme-claimable total)",
                new_x="LMARGIN", new_y="NEXT")
        doc.ln(2)
        _table_head()
        doc.set_font(FONT, "", 8)
        for it in ann.get("items") or []:
            cells = [
                "-",
                _s(it.get("name")),
                _s(it.get("rate")),
                _s(it.get("qty")),
                _s(it.get("amount")) if it.get("amount") else
                ("REJECTED QTY" if it.get("status") == "quantity_invalid" else "REVIEW"),
            ]
            if len(cells[1]) > 56:
                cells[1] = cells[1][:54] + ".."
            for w, val, a in zip(widths, cells, aligns):
                doc.cell(w, 5.5, val, border=1, align=a)
            doc.ln()
        doc.set_font(FONT, "B", 8.5)
        doc.cell(sum(widths) - 34, 6, "Annexure total (patient payable / unclassified)",
                 border=1)
        doc.cell(34, 6, f"RS {_s(ann.get('total'))}", border=1, align="R")
        doc.ln()

    return doc.output()
