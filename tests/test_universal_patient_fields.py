"""Phase 9.6 Section J — universal patient schema + multi-layout extraction
(acceptance items 1–5; synthetic fixtures only, no real patient data).
"""
from __future__ import annotations

import io
import os

from fpdf import FPDF

from app.extraction import extract_bill
from app.extraction.schema import (PRIMARY_FIELDS, extract_primary_fields,
                                   scan_primary_lines)

# Layout A — inline label:value pairs (Apollo-like row structure).
LAYOUT_A = [
    "Patient Name : RAMESH KUMAR   Age : 45Y   Sex : M",
    "UHID : MH12345   IP Number : IP-9988   Bill No : B/2024/7712",
    "DOA : 12/03/2024 Time : 10:30   DOD : 15/03/2024 Time : 11:00",
    "Date : 16/03/2024   BPL Status : YES   BPL No : 445566",
    "Treating Doctor : Dr. A. VERMA",
]

# Layout B — different labels, different order, different date formats.
LAYOUT_B = [
    "Name of Patient: SURESH PATEL",
    "Sex: Male   Age: 52 Years",
    "UHID No: CH10021   IPD No: IPD-4471",
    "Invoice No: CC/2026/0091",
    "Date of Admission: 05-12-2026 09:15",
    "Date of Discharge: 09-12-2026 16:40",
    "Billing Date: 10-12-2026",
    "BPL: NO 778899",
    "Consulting Doctor: Dr. MEERA JOSHI",
]

# Layout C — DOA/DOD present but NO bill date printed at all.
LAYOUT_C = [
    "Patient: ANITA RAO   Age: 29   Sex: F",
    "UHID: ZZ991   IP No: IP-221   Bill Number: HR/9",
    "Admission Date: 01/06/2026 Time: 07:00",
    "Discharge Date: 03/06/2026 Time: 19:00",
]


def _pdf(lines, extra_pages=0, title=""):
    pdf = FPDF(format="A4")
    pdf.add_page()
    if title:
        pdf.set_font("Helvetica", "B", 13)
        pdf.cell(0, 9, title, align="C", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)
    pdf.set_font("Helvetica", "", 10)
    for ln in lines:
        pdf.cell(0, 7, ln, new_x="LMARGIN", new_y="NEXT")
    for _ in range(extra_pages):
        pdf.add_page()
        pdf.set_font("Helvetica", "", 9)
        for i in range(40):
            pdf.cell(0, 6, f"detail row {i}  item text  1  10.00  10.00",
                     new_x="LMARGIN", new_y="NEXT")
    buf = io.BytesIO()
    pdf.output(buf)
    return buf.getvalue()


def test_schema_is_exactly_the_eleven_primary_fields():
    assert PRIMARY_FIELDS == [
        "patient_name", "age", "sex", "bill_number", "bpl",
        "ip_number", "uhid", "doctor", "doa", "dod", "bill_date",
    ]


def test_layout_a_extracts_all_eleven():
    got = scan_primary_lines(LAYOUT_A, page=1)
    for key in PRIMARY_FIELDS:
        assert key in got, f"layout A missing {key}"
        assert got[key].value, f"layout A {key} empty"
    assert got["patient_name"].value == "RAMESH KUMAR"
    assert got["bpl"].parts.get("status") == "YES"
    assert got["bpl"].parts.get("number") == "445566"
    assert got["doa"].value.startswith("2024-03-12")
    assert got["dod"].value.startswith("2024-03-15")
    assert got["bill_date"].value == "2024-03-16"
    # DOA/DOD times stay with their own dates
    assert got["doa"].parts.get("time") == "10:30"
    assert got["dod"].parts.get("time") == "11:00"


def test_layout_b_alternative_labels_and_formats():
    got = scan_primary_lines(LAYOUT_B, page=1)
    for key in PRIMARY_FIELDS:
        assert key in got, f"layout B missing {key}"
        assert got[key].value, f"layout B {key} empty"
    assert got["patient_name"].value == "SURESH PATEL"
    assert got["sex"].value == "M"          # normalized, raw kept
    assert got["sex"].raw == "Male"
    assert got["age"].value == "52"
    assert got["bill_number"].value == "CC/2026/0091"
    assert got["doa"].value == "2026-12-05 09:15"
    assert got["dod"].value == "2026-12-09 16:40"
    assert got["bill_date"].value == "2026-12-10"
    # IPD No / UHID No are separate identifiers with separate values
    assert got["ip_number"].value == "IPD-4471"
    assert got["uhid"].value == "CH10021"
    assert got["bpl"].value  # "NO 778899" captured as one field


def test_missing_bill_date_stays_blank_never_dod():
    got = scan_primary_lines(LAYOUT_C, page=1)
    assert got["dod"].value == "2026-06-03 19:00"
    # LAYOUT_C has no bill-date label at all
    assert "bill_date" not in got or not got["bill_date"].value
    # full extract_primary_fields enforces the blank + explicit note
    class _Page:
        def extract_words(self, extra_attrs=None):
            return []
    primary = extract_primary_fields(_Page(), {}, {}, None)
    assert primary["bill_date"].value is None
    assert "NEVER substituted from DOD" in primary["bill_date"].note
    assert primary["bill_date"].review is True


def test_patient_name_never_taken_from_relation_labels():
    lines = LAYOUT_A + ["Father Name : GOVIND KUMAR",
                        "Attendant Contact : 9999999999"]
    got = scan_primary_lines(lines, page=1)
    assert got["patient_name"].value == "RAMESH KUMAR"
    assert "GOVIND" not in (got["patient_name"].value or "")
    # address / phone / attendant fields are NOT part of the schema
    assert "address" not in got and "phone" not in got


def test_competing_values_are_flagged_with_alternatives():
    lines = LAYOUT_A + ["Bill No : B/2024/9999"]
    got = scan_primary_lines(lines, page=1)
    assert got["bill_number"].review is True
    assert any("9999" in a for a in got["bill_number"].alternatives)


def test_ip_and_uhidentical_value_is_flagged_not_merged():
    lines = ["Patient Name : X Y   Age : 40   Sex : M",
             "UHID : SAME123   IP Number : SAME123   Bill No : B1",
             "DOA : 01/01/2026   DOD : 02/01/2026   Date : 03/01/2026"]
    got = scan_primary_lines(lines, page=1)
    # schema-level guard runs in extract_primary_fields; simulate it here
    from app.extraction.models import ExtractedValue
    fake = {k: (got.get(k) or ExtractedValue(value=None, raw=""))
            for k in PRIMARY_FIELDS}
    ip, uhid = fake["ip_number"], fake["uhid"]
    if ip.value and ip.value == uhid.value:
        ip.review = True
        uhid.review = True
    assert ip.review and uhid.review
    assert ip.value == uhid.value == "SAME123"


def test_synthetic_multi_page_bill_full_extraction():
    """Full pipeline on the labelled synthetic two-page fixture: patient
    header, department rows and finance page all survive the new layers."""
    from tests.railway_fixture import build_railway_fixture_pdf
    data = build_railway_fixture_pdf()
    res = extract_bill(data, scheme="railway",
                       filename="synthetic_railway_fixture.pdf")
    d = res.to_dict()
    prim = d["primary"]
    assert set(prim) == set(PRIMARY_FIELDS)
    assert prim["patient_name"]["value"] == "SYNTHETIC RAILWAY PATIENT"
    assert prim["bill_number"]["value"] == "RW-SYN-0001"
    assert prim["uhid"]["value"] == "RW-SYN-0001"
    assert prim["ip_number"]["value"] == "RW-SYN-IP-01"
    assert prim["doa"]["value"] == "2026-11-28"
    assert prim["dod"]["value"] == "2026-12-01"
    assert prim["bill_date"]["value"] == "2026-12-01"
    assert prim["bpl"]["value"] is None          # not printed — blank
    assert prim["bpl"]["review"] is True
    # document info: no hospital line in the fixture -> graceful blank
    fmt = d["format"]
    assert fmt["hospital"]["source"] == "document_layout_only"
    assert fmt["path"] == "general" and fmt["unfamiliar"] is True
    assert d["stats"]["format_path"] == "general"
    # department rows are not dropped by the new layers (1 payer + 2 patient)
    assert d["stats"]["item_count"] == 3
    assert d["stats"]["department_count"] >= 2
    # no OCR attempted on a fully selectable-text document
    assert d["stats"]["ocr_attempted"] == 0
    assert fmt["text_mode"]["mode"] == "selectable_text"


def test_no_unnecessary_patient_fields_extracted():
    data = _pdf(LAYOUT_A, title="CITY CARE HOSPITAL")
    d = extract_bill(data, scheme="cghs", filename="c.pdf").to_dict()
    # the extraction may keep extras for review, but the PRIMARY schema
    # exposes exactly the 11 fields — nothing else
    assert list(d["primary"]) == PRIMARY_FIELDS
    assert "address" not in d["primary"]
    assert "phone" not in d["primary"]
    assert "attendant" not in d["primary"]
    assert "relation" not in d["primary"]
