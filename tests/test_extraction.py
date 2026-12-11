"""Phase 2 tests: hospital bill extraction against the five real source PDFs.

Assertions use actual extracted data — header fields, financials, department
and line-item counts, per-group reconciliation, and the exact set of printed
discrepancies (never adjusted in the source values).
"""
from __future__ import annotations

from decimal import Decimal

# ---------------------------------------------------------------------------
# Expected results per bill (measured against the source PDFs; see
# PROJECT_INPUT_AUDIT.md for the independent Phase 0 measurements).
# ---------------------------------------------------------------------------
EXPECTED = {
    "35394.pdf": {
        "page1_rows": 12, "dept_records": 13,
        "items": 1149, "payer_items": 1101, "patient_items": 48,
        "match": 1135, "nocheck": 14,
        "warnings": {"header_marker_e", "payer_total_mismatch",
                     "patient_total_mismatch", "service_amount_rounding",
                     "deposit_to_pay_mismatch"},
        "service": "1,551,853.00", "page1_sum": "1,551,852.53",
        "payer_printed": "1,528,023.00", "patient_printed": "23,830.00",
    },
    "39538(1).pdf": {
        "page1_rows": 13, "dept_records": 14,
        "items": 1419, "payer_items": 1355, "patient_items": 64,
        "match": 1386, "nocheck": 33,
        "warnings": {"payer_total_mismatch", "patient_total_mismatch",
                     "service_amount_rounding", "deposit_to_pay_mismatch"},
        "service": "1,279,654.00", "page1_sum": "1,279,653.59",
        "payer_printed": "1,248,055.00", "patient_printed": "31,599.00",
    },
    "43252.pdf": {
        "page1_rows": 14, "dept_records": 15,
        "items": 984, "payer_items": 967, "patient_items": 17,
        "match": 962, "nocheck": 22,
        "warnings": {"payer_total_mismatch", "patient_total_mismatch",
                     "service_amount_rounding"},
        "service": "1,488,205.00", "page1_sum": "1,488,205.23",
        "payer_printed": "1,480,744.00", "patient_printed": "7,461.00",
    },
    "43514.pdf": {
        "page1_rows": 14, "dept_records": 15,
        "items": 1395, "payer_items": 1369, "patient_items": 26,
        "match": 1357, "nocheck": 38,
        "warnings": {"header_marker_e", "payer_total_mismatch",
                     "service_amount_rounding"},
        "service": "1,094,827.00", "page1_sum": "1,094,826.77",
        "payer_printed": "1,072,326.00", "patient_printed": "22,501.00",
    },
    "44061.pdf": {
        "page1_rows": 15, "dept_records": 18,
        "items": 2451, "payer_items": 2351, "patient_items": 100,
        "match": 2403, "nocheck": 48,
        "warnings": {"header_marker_e", "payer_total_mismatch",
                     "patient_total_mismatch", "service_amount_rounding",
                     "authorization_vs_payer_mismatch",
                     "to_pay_vs_patient_mismatch"},
        "service": "3,349,069.00", "page1_sum": "3,349,068.56",
        "payer_printed": "3,250,902.00", "patient_printed": "98,167.00",
    },
}


def _paise(text: str) -> int:
    return int(Decimal(text.replace(",", "")) * 100)


def _dept(result, name, section="payer"):
    return [d for d in result.departments if d["name"] == name and d["section"] == section][0]


# ---------------------------------------------------------------------------
# 1. Patient / bill header fields with evidence, no invented values
# ---------------------------------------------------------------------------
def test_header_35394_fields_and_evidence(bill_35394):
    p, b = bill_35394.patient, bill_35394.bill
    assert p["patient_name"].value == "Mr. H K TORIYA"
    assert p["age"].value == "83Yr 6Mth 21Days"
    assert p["sex"].value == "Male"
    assert p["uhid"].value == "ASHB.0000109897"
    assert p["ip_number"].value == "BPLIP35394"
    assert p["doctor"].value == "Dr. NandKishore Arvind"
    assert p["speciality"].value == "UROLOGY"
    assert p["ward_name"].value == "MICU"
    assert p["bed_no"].value == "MI10(ICU )"
    assert p["address"].value.startswith("BAGHMUGHALIYA")
    assert "No:91-9479596376" in p["address"].value
    assert b["bill_number"].value == "BPL-ICR-25689"
    assert b["bill_date"].value == "26-Jun-2026"
    assert b["bill_time"].value == "20:35:48"
    assert b["admission_datetime"].value == "30-May-2026 16:39:05 pm"
    assert b["discharge_datetime"].value == "26-Jun-2026 14:53:00 pm"
    assert b["employer_name"].value == "APOLLO BHOPAL GENERAL"
    assert "CGHS" in b["tpa_corporate"].value
    # evidence: page + context on every found value
    for ev in list(p.values()) + list(b.values()):
        if ev.value:
            assert ev.page == 1
            assert ev.context
    # not invented: labels with no printed value stay None and are flagged
    assert p["pan_number"].value is None and p["pan_number"].review
    assert b["authorization_no"].value is None and b["authorization_no"].review


def test_header_39538_address_name_label(bill_39538):
    p = bill_39538.patient
    assert p["patient_name"].value == "Mr. KAMTA PRASAD TIWARI"
    assert p["relation"].value == "SASHANK"          # Guardian line
    assert "HOSHANGABAD" in p["address"].value
    assert p["ip_number"].value == "BPLIP39538"
    assert bill_39538.bill["bill_number"].value == "BPL-ICR-29191"


def test_header_43514_markers_and_placeholders(bill_43514):
    p, b = bill_43514.patient, bill_43514.bill
    assert p["patient_name"].value == "Mr. ONKAR PRASAD DUBE"
    assert p["relation"].value == "MRS DUBE"
    assert p["pan_number"].value == "AEEPD5459A"
    assert b["bill_to"].value == "-"                 # printed placeholder, kept verbatim
    assert b["authorization_no"].value == "-"        # printed placeholder, kept verbatim
    assert b["admission_datetime"].value == "10-Oct-2026 12:10:40 pm"  # (E) not swallowed
    assert any(w.code == "header_marker_e" for w in bill_43514.warnings)


def test_header_43252_and_44061(bill_43252, bill_44061):
    assert bill_43252.patient["patient_name"].value == "Mr. MICHEAL TOPPO"
    assert bill_43252.patient["ward_name"].value == "5th Floor Semi Private rooms"
    assert bill_44061.patient["patient_name"].value == "Mr. SANTOSH KUMAR SHARMA"
    assert bill_44061.bill["bill_number"].value == "BPL-ICR-33538"
    assert bill_44061.bill["bill_date"].value == "06-Dec-2026"


# ---------------------------------------------------------------------------
# 2. Financial summary — printed values exact, evidence preserved
# ---------------------------------------------------------------------------
def test_finance_35394(bill_35394):
    f = bill_35394.finance_fields
    assert f["service_amount"].value == "1,551,853.00"
    assert f["total_discount"].value == "0.00"
    assert f["tax_invoice"].value == "0.00"
    assert f["total_payable_amount"].value == "1,551,853.00"
    assert f["authorization_amount"].value == "1,528,023.00"
    assert f["authorization_payer"].value.startswith("CENTRAL GOVERNMENT")
    assert f["deposit"].value == "23,831.00" and f["deposit_non_cash"].value == "23,831.00"
    assert f["to_pay"].value == "23,830.00"
    assert f["refund"].value == "0.00"
    assert f["net_payable"].value == "1,528,023.00"
    assert f["amount_in_words"].value.startswith("Fifteen Lakhs")
    assert f["service_amount"].page == 2
    # normalized summary exists with exact Decimal arithmetic
    assert bill_35394.finance is not None
    assert bill_35394.finance.service_amount == Decimal("1551853.00")


def test_finance_44061_printed_values(bill_44061):
    f = bill_44061.finance_fields
    assert f["service_amount"].value == "3,349,069.00"
    assert f["authorization_amount"].value == "3,250,901.00"
    assert f["deposit"].value == "98,206.00"
    assert f["to_pay"].value == "98,168.00"
    assert f["refund"].value == "38.00"


# ---------------------------------------------------------------------------
# 3. Department / line-item counts and reconciliation (the correctness bar:
#    zero group-subtotal, dept-total and page-1 mismatches on all 5 bills)
# ---------------------------------------------------------------------------
def test_department_and_item_counts(bills):
    for name, exp in EXPECTED.items():
        r = bills[name]
        assert len(r.page1_summary) == exp["page1_rows"], name
        assert len(r.departments) == exp["dept_records"], name
        assert r.stats["item_count"] == exp["items"], name
        assert r.stats["payer_item_count"] == exp["payer_items"], name
        assert r.stats["patient_item_count"] == exp["patient_items"], name
        assert r.stats["amount_match_count"] == exp["match"], name
        assert r.stats["no_check_count"] == exp["nocheck"], name
        assert r.stats["amount_mismatch_count"] == 0, name
        assert r.stats["review_item_count"] == 0, name


def test_every_dept_total_reconciles_exactly(bills):
    """Printed dept total == independently summed line items, per dept."""
    for name, r in bills.items():
        for d in r.departments:
            assert d["printed_dept_total"] is not None, (name, d["name"])
            assert d["computed_paise"] == _paise(d["printed_dept_total"]), \
                (name, d["section"], d["name"], d["printed_dept_total"])
        # section sums equal the page-1 department sum exactly
        assert r.totals["sections_sum"] == r.totals["page1_department_sum"], name


def test_no_reconciliation_error_warnings(bills):
    forbidden = {"group_subtotal_mismatch", "dept_total_mismatch",
                 "page1_dept_mismatch", "dept_missing_page1",
                 "dept_missing_sections", "missing_dept_total",
                 "missing_finance_field", "missing_printed_total"}
    for name, r in bills.items():
        codes = {w.code for w in r.warnings}
        assert not (codes & forbidden), (name, codes & forbidden)


def test_expected_warning_sets_and_values(bills):
    for name, exp in EXPECTED.items():
        r = bills[name]
        assert {w.code for w in r.warnings} == exp["warnings"], name
        assert r.totals["printed_service_amount"] == exp["service"], name
        assert r.totals["page1_department_sum"] == exp["page1_sum"], name
        assert r.totals["printed_payer_total"] == exp["payer_printed"], name
        assert r.totals["printed_patient_total"] == exp["patient_printed"], name

    # exact printed rounding / ₹1 artifacts, never adjusted
    w = {x.code: x for x in bills["35394.pdf"].warnings}
    assert w["service_amount_rounding"].details["delta"] == "0.47"
    assert w["deposit_to_pay_mismatch"].details["delta"] == "1.00"
    w44 = {x.code: x for x in bills["44061.pdf"].warnings}
    assert w44["authorization_vs_payer_mismatch"].details["delta"] == "-1.00"
    assert w44["to_pay_vs_patient_mismatch"].details["delta"] == "1.00"
    assert w44["service_amount_rounding"].details["delta"] == "0.44"


# ---------------------------------------------------------------------------
# 4. Representative line items from every distinct department layout
# ---------------------------------------------------------------------------
def test_sample_rows_35394_layouts(bill_35394):
    # Blood Bank — 3-line alias cell
    bb = _dept(bill_35394, "Blood Bank Procedure")["items"][0]
    assert bb.item_name == "BLOOD TRANSFUSION CHARGE"
    assert bb.alias_parts == ["CGHS-C", "C008-20", "25"]
    assert bb.amount == "3150.00" and bb.check == "amount_match"
    assert bb.source_page == 3

    # Cathlab — fractional qty, reference-heavy name
    cl = _dept(bill_35394, "Cathlab Consumables")["items"][0]
    assert cl.qty == "0.25" and cl.amount == "609.38"
    assert cl.unit_rate == "2437.50" and cl.check == "amount_match"

    # Consultation — doctor cell wraps across lines with speciality
    cs = _dept(bill_35394, "Consultation")["items"][0]
    assert cs.item_name == "IP CONSULTATION CHARGES"
    assert "UROLOGY" in cs.doctor_raw
    assert cs.amount == "350.00"

    # Equipment — duration qty (non-numeric) => arithmetic check skipped
    eq = _dept(bill_35394, "Equipment")["items"][0]
    assert eq.qty_raw == "336hr 35min" and eq.qty is None
    assert eq.unit == "hr+min" and eq.check == "no_check"
    assert eq.confidence == "medium"
    assert eq.start_date_raw.startswith("12/06/2026")

    # Investigations — order number embedded in the name
    iv = _dept(bill_35394, "Investigations")["items"][0]
    assert "POTASSIUM" in iv.item_name and "(232087 )" in iv.description_raw
    assert iv.alias_parts[:2] == ["CGHS-L", "B093-20"]

    # OT Pharmacy — multi-line name with HSN/PMIS continuation
    ot = [i for i in _dept(bill_35394, "OT Pharmacy")["items"]
          if "THEMIFENT" in i.description_raw][0]
    assert ot.item_name == "THEMIFENT 50MCG 10ML INJ"
    assert ot.hsn == "30049099" and ot.pmis_reference == "404864173"
    assert ot.amount == "223.85" and ot.check == "amount_match"

    # Room Rent — name with printed parentheses preserved
    rr = _dept(bill_35394, "Room Rent")["items"][0]
    assert rr.item_name == "ROOM RENT(ICU )"
    assert rr.amount == "5400.00"

    # Patient section — glued SL+code token split with evidence kept
    pt = _dept(bill_35394, "IP Pharmacy", "patient_payable")["items"][0]
    assert pt.sl_no == "1" and pt.service_code == "76085"
    assert pt.item_name == "AVAGARD HANDRUB 500ML -9263 IN(3M)"
    assert pt.hsn == "90183990" and pt.pmis_reference == "404808177"
    assert pt.amount == "1012.50" and pt.section == "patient_payable"


def test_sample_rows_other_bills(bill_44061, bill_43252):
    # SL printed with thousands comma past 999 — still a separate row
    ip = _dept(bill_44061, "IP Pharmacy")["items"]
    row = [i for i in ip if i.sl_no == "1,000"][0]
    assert row.service_code == "48355"
    assert row.amount == "135.63" and row.check == "amount_match"
    assert len(ip) == 999 + 342  # 1..999 plus comma-numbered rows

    # Outsource Investigations — lab name + code cell on continuation lines
    os_ = _dept(bill_43252, "Outsource Investigations")["items"][0]
    assert os_.amount == "15300.00"
    assert "CGHS-L" in os_.alias_parts
    assert "SRL" in os_.item_name


def test_no_duplicate_merging(bill_35394):
    """Identical descriptions stay as separate printed rows."""
    patient = _dept(bill_35394, "IP Pharmacy", "patient_payable")["items"]
    dupes = [i for i in patient if i.item_name.startswith("DC UNDER PAD")]
    assert len(dupes) >= 5
    assert len({i.sl_no for i in dupes}) == len(dupes)   # each SL kept
    assert all(i.amount for i in dupes)                  # amounts individually parseable
    # every row carries its own raw source text + page
    assert all(i.raw_text and i.source_page for i in dupes)


# ---------------------------------------------------------------------------
# 5. Output contract (dict shape used by the API/UI)
# ---------------------------------------------------------------------------
def test_to_dict_contract(bill_35394):
    d = bill_35394.to_dict()
    assert set(d) >= {"source", "patient", "bill", "finance", "page1_summary",
                      "departments", "totals", "warnings", "stats"}
    assert d["source"]["sha256"] and d["source"]["pages"] == 78
    assert d["patient"]["uhid"]["value"] == "ASHB.0000109897"
    assert d["patient"]["uhid"]["page"] == 1
    dept = d["departments"][0]
    assert {"name", "section", "pages", "printed_subtotals",
            "printed_dept_total", "computed_total", "items"} <= set(dept)
    item = dept["items"][0]
    for key in ("department", "section", "sl_no", "service_code",
                "description_raw", "item_name", "hsn", "pmis_reference",
                "alias_parts", "qty_raw", "unit_rate_raw", "amount_raw",
                "raw_text", "source_page", "confidence", "review", "check"):
        assert key in item, key
