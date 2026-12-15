"""Phase 9.6 Section G — Standard Government Bill (acceptance 5, 6, 7).

Sections A–E: patient facts, hospital/bill info, bill items, financial
reconciliation and correction history. Originals are never overwritten;
printed amounts are recorded, never adjusted.
"""
from __future__ import annotations

from app.extraction.schema import PRIMARY_FIELDS
from app.models import CGHSClaim, RailwayClaim
from app.standard_bill import (STANDARD_BILL_LABEL, STANDARD_BILL_NOTICE,
                               build_standard_bill)

# ---- acceptance 7: synthetic claim (no real patient data) ---------------
SAMPLE = {
    "patient_name": "TEST PATIENT SYNTHETIC",
    "age_raw": "40",
    "sex": "M",
    "bpl": "YES 123456",
    "uhid": "SYN-1001",
    "ip_number": "SYN-IP-01",
    "doctor": "DR SYNTHETIC",
    "doa_raw": "2026-11-28 09:15",
    "dod_raw": "2026-12-01 17:40",
}
PRINTED_TOTALS = {
    "printed_grand_total": "1000.00",
    "payer_section_sum": "750.00",
    "patient_section_sum": "250.00",
}


def _claim(**over):
    base = {
        "scheme": "railway",
        "claim_id": "rw-00000000000001",
        "status": "draft",
        "patient": dict(SAMPLE),
        "bill": {"bill_number": "SYN-BILL-0001",
                 "bill_date_raw": "2026-12-02",
                 "hospital_footer": "SYNTHETIC TEST HOSPITAL"},
        "line_items": [
            {"scheme": "railway", "department": "IP PHARMACY (123456)",
             "section": "payer", "sl_no": "1", "service_code": "100101",
             "description_raw": "SYN ITEM A", "qty_raw": "1",
             "unit_rate_raw": "500.00", "amount_raw": "500.00",
             "amount": "500.00", "source_page": 1},
            {"scheme": "railway", "department": "IP PHARMACY (123456)",
             "section": "payer", "sl_no": "2", "service_code": "100102",
             "description_raw": "SYN ITEM B", "qty_raw": "1",
             "unit_rate_raw": "250.00", "amount_raw": "250.00",
             "amount": "250.00", "source_page": 1},
            {"scheme": "railway", "department": "OP PHARMACY (654321)",
             "section": "patient_payable", "sl_no": "1",
             "service_code": "200201", "description_raw": "SYN ITEM C",
             "qty_raw": "1", "unit_rate_raw": "250.00",
             "amount_raw": "250.00", "amount": "250.00", "source_page": 1},
        ],
        "finance": {"service_amount": "1000.00",
                    "exact_department_sum": "1000.00",
                    "total_payable": "1000.00",
                    "amount_in_words": "RUPEES ONE THOUSAND ONLY",
                    "discrepancies": []},
        "reconciliation": {"scheme": "railway",
                           "patient_payable": "250.00",
                           "payer_payable": "750.00",
                           "status": "reconciled"},
        "extraction": {"primary": {},
                       "format": {"hospital": {"value": None}},
                       "totals": dict(PRINTED_TOTALS)},
        "corrections": [],
        "railway_corrections": [],
        "railway_voids": [],
        "railway_manual_items": [],
    }
    base.update(over)
    cls = RailwayClaim if base.get("scheme") == "railway" else CGHSClaim
    return cls.from_dict(base)


def _sec_a(bill):
    return {r["key"]: r for r in bill["section_a"]}


# ---- acceptance 5: Sections A–E ----------------------------------------
def test_sections_a_to_e_present_with_labels():
    bill = build_standard_bill(_claim().to_dict())
    assert bill["label"] == STANDARD_BILL_LABEL
    assert bill["official_format"] is False     # honest: not a govt template
    assert STANDARD_BILL_NOTICE
    for key in ("section_a", "section_b", "section_c", "section_d",
                "section_e"):
        assert key in bill
    # Section A = exactly the 11 primary fields, in schema order
    assert [r["key"] for r in bill["section_a"]] == list(PRIMARY_FIELDS)
    assert [r["label"] for r in bill["section_a"]]
    # Section B is hospital/document info, separate from patient facts
    assert "hospital_name" in bill["section_b"]
    assert "patient_name" not in bill["section_b"]


def test_doa_and_dod_kept_distinct_and_bill_date_independent():
    claim = _claim(bill={"bill_number": "SYN-BILL-0001",
                         "bill_date_raw": "2026-11-27",
                         "hospital_footer": "SYNTHETIC TEST HOSPITAL"})
    a = _sec_a(build_standard_bill(claim.to_dict()))
    assert a["doa"]["value"] == "2026-11-28 09:15"
    assert a["dod"]["value"] == "2026-12-01 17:40"
    assert a["doa"]["value"] != a["dod"]["value"]
    # bill date is the bill's own date, not derived from discharge
    assert a["bill_date"]["value"] == "2026-11-27"


def test_ip_and_uhid_are_separate_fields():
    a = _sec_a(build_standard_bill(_claim().to_dict()))
    assert a["ip_number"]["value"] == "SYN-IP-01"
    assert a["uhid"]["value"] == "SYN-1001"
    assert a["ip_number"]["value"] != a["uhid"]["value"]


def test_missing_primary_facts_render_blank_not_fabricated():
    claim = _claim(patient={"bpl": "", "uhid": "", "ip_number": ""},
                   bill={"bill_number": "", "bill_date_raw": "",
                         "hospital_footer": "SYNTHETIC TEST HOSPITAL"})
    bill = build_standard_bill(claim.to_dict())
    a = _sec_a(bill)
    for key in ("bpl", "uhid", "ip_number", "doa", "dod", "bill_date"):
        assert not a[key]["value"], key       # None/"" — never fabricated
    # a warning names every blank field honestly
    warn = [w for w in bill["warnings"]
            if w["code"] == "missing_primary_fields"]
    assert warn and "BPL" in warn[0]["message"]


def test_no_forbidden_patient_fields_in_section_a():
    bill = build_standard_bill(_claim().to_dict())
    blob = str(bill["section_a"]).lower()
    for token in ("address", "phone", "mobile", "attendant", "relation"):
        assert token not in blob


# ---- acceptance 6: reconciliation --------------------------------------
def test_section_c_items_come_from_claim():
    bill = build_standard_bill(_claim().to_dict())
    sec = bill["section_c"]
    names = [it.get("description_raw") for g in sec for it in g["items"]]
    assert "SYN ITEM A" in names and "SYN ITEM C" in names
    depts = [g["department"] for g in sec]
    assert "IP PHARMACY (123456)" in depts


def test_section_d_printed_amounts_recorded_not_adjusted():
    claim = _claim(finance={
        "service_amount": "1000.00",
        "exact_department_sum": "999.99",      # printed says 999.99
        "total_payable": "999.99",
        "amount_in_words": "",
        "discrepancies": [],
    })
    bill = build_standard_bill(claim.to_dict())
    sec = bill["section_d"]
    # the printed original is preserved verbatim
    assert sec["printed"]["department_total_printed"] == "999.99"
    # the computed sum of the same lines is separate
    assert sec["computed_lines_total"] == "1,000.00"
    # the difference is recorded, never back-edited into either value
    codes = [d["code"] for d in sec["discrepancies"]]
    assert "lines_vs_printed_department_total" in codes
    diff = [d for d in sec["discrepancies"]
            if d["code"] == "lines_vs_printed_department_total"][0]
    assert diff["printed"] == "999.99"
    assert diff["computed"] == "1,000.00"
    assert "never adjusted" in sec["note"]


def test_paise_exact_summation():
    def _row(sl, amt):
        return {"scheme": "railway", "department": "D (111111)",
                "section": "payer", "sl_no": sl, "service_code": sl,
                "description_raw": f"ITEM {sl}", "qty_raw": "1",
                "unit_rate_raw": amt, "amount_raw": amt,
                "amount": amt, "source_page": 1}
    claim = _claim(line_items=[_row("1", "33.33"), _row("2", "33.33"),
                               _row("3", "33.34")])
    bill = build_standard_bill(claim.to_dict())
    assert bill["section_d"]["computed_lines_total"] == "100.00"


def test_section_e_lists_audit_events_with_reasons():
    claim = _claim(corrections=[{
        "kind": "patient_field", "field": "patient_name",
        "original": "OLD NAME", "value": "NEW NAME",
        "reason": "doctor dictated wrong name", "user": "tester",
        "at": "2026-12-01T10:00:00Z",
        "evidence": {"page": 1, "raw": "Name : OLD NAME"},
        "reversed": False,
    }])
    bill = build_standard_bill(claim.to_dict())
    assert len(bill["section_e"]) == 1
    row = bill["section_e"][0]
    assert row["kind"] == "patient_field"
    assert row["field"] == "patient_name"
    assert row["original"] == "OLD NAME"
    assert row["corrected"] == "NEW NAME"
    assert row["reason"] == "doctor dictated wrong name"
    assert row["user"] == "tester"
    assert row["reversed"] is False


def test_corrections_never_overwrite_originals():
    claim = _claim(corrections=[{
        "kind": "patient_field", "field": "patient_name",
        "original": "TEST PATIENT SYNTHETIC", "value": "FIXED NAME",
        "reason": "typo", "user": "tester",
        "at": "2026-12-01T10:00:00Z", "evidence": {}, "reversed": False,
    }])
    a = _sec_a(build_standard_bill(claim.to_dict()))
    assert a["patient_name"]["value"] == "FIXED NAME"
    assert a["patient_name"]["corrected"] is True
    assert a["patient_name"]["original_value"] == "TEST PATIENT SYNTHETIC"
    # the original also remains in Section E
    assert build_standard_bill(claim.to_dict())["section_e"][0]["original"] == \
        "TEST PATIENT SYNTHETIC"


def test_railway_marker_never_present():
    for scheme in ("railway", "cghs"):
        bill = build_standard_bill(_claim(scheme=scheme).to_dict())
        assert bill["scheme"] == scheme
        # no portal paste anywhere in the standard bill
        assert "portal" not in str(bill).lower()


def test_fallback_when_extraction_absent_is_honest():
    claim = _claim(extraction={})
    bill = build_standard_bill(claim.to_dict())
    sec_d = bill["section_d"]
    # no printed totals in the source -> blank, never 0.00
    assert not sec_d["printed"]["printed_grand_total"]
    assert not sec_d["printed"]["payer_section_sum"]
    # items still come from the claim even without an extraction dict
    assert bill["section_c"]
    # Section B source fields blank but present
    assert "source_file" in bill["section_b"]
