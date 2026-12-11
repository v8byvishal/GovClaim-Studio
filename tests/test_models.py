"""Phase 1 test: data-model creation, serialization, and local storage."""
import json
from decimal import Decimal

import pytest

from app.models import (
    CGHSClaim,
    DepartmentLineItem,
    Discrepancy,
    DuplicateReviewDecision,
    Evidence,
    FinancialSummary,
    PatientAdmissionDetails,
    PortalClaimPaste,
    RailwayClaim,
    ReconciliationResult,
    new_claim,
)
from app.storage import ClaimStore


def test_create_cghs_claim_with_all_model_parts():
    claim = new_claim("cghs")
    assert isinstance(claim, CGHSClaim)

    # Synthetic fixture values only — no real patient data in distributable tests.
    claim.patient = PatientAdmissionDetails(
        patient_name="SYNTHETIC TEST PATIENT",
        age_raw="30Yr 0Mth 0Days",
        sex="Male",
        uhid="TEST.UHID.0001",
        ip_number="TESTIP000001",
        relation_label="Father Name",
        relation_value=".",
        evidence={"uhid": Evidence(source_file="synthetic.pdf", page=1,
                                   context="UHID : TEST.UHID.0001")},
    )
    claim.finance = FinancialSummary(
        service_amount=Decimal("1000.00"),
        net_payable=Decimal("950.00"),
        amount_in_words="One Thousand Only",
        raw={"Service Amount": "1,000.00"},
        exact_department_sum=Decimal("999.53"),
        discrepancies=[Discrepancy(
            field="service_amount",
            printed_a="1,000.00",
            printed_b="999.53",
            detail="printed total is rounded to rupees; dept sum is paise-exact",
        )],
    )
    claim.line_items = [DepartmentLineItem(
        scheme="cghs", department="OT Pharmacy", section="payer",
        sl_no="1", service_code="00001", description_raw="TEST INJECTION 10ML INJ",
        hsn="30049099", pmis_reference="PMIN000000001",
        qty_raw="1.00", qty=Decimal("1.00"),
        unit_rate_raw="10.00", unit_rate=Decimal("10.00"),
        discount_pct_raw="0", amount_raw="10.00", amount=Decimal("10.00"),
        source_page=1,
    )]
    claim.portal_paste = PortalClaimPaste(scheme="cghs", raw_text="<portal rows>")
    claim.duplicate_decisions = [DuplicateReviewDecision(
        scheme="cghs", candidate_id="dup-1",
        identity={"code": "64614", "name": "GLUCI I.V. 10ML INJ", "strength": "10ML",
                  "form": "INJ", "pack": "", "unit": "ML", "payer_group": "CGHS"},
        decision="pending",
    )]
    claim.reconciliation = ReconciliationResult(
        scheme="cghs",
        hospital_bill_total=Decimal("1000.00"),
        payer_payable=Decimal("950.00"),
        patient_payable=Decimal("50.00"),
        status="flagged",
        discrepancies=[Discrepancy(field="to_pay", printed_a="50.00",
                                   printed_b="51.00",
                                   detail="deposit exceeds to-pay by Re 1; refund printed 0.00")],
    )

    data = claim.to_dict()
    json.dumps(data)  # must be JSON-serializable
    assert data["scheme"] == "cghs"
    assert data["finance"]["service_amount"] == "1,000.00"
    assert data["line_items"][0]["amount"] == "10.00"
    assert data["reconciliation"]["status"] == "flagged"
    assert data["finance"]["discrepancies"][0]["printed_b"] == "999.53"


def test_create_railway_claim_independently():
    claim = new_claim("railway")
    assert isinstance(claim, RailwayClaim)
    assert claim.scheme == "railway"
    assert claim.rate_catalogue_status == "pending_catalogue"
    claim.patient = PatientAdmissionDetails(patient_name="Railway Beneficiary")
    data = claim.to_dict()
    assert data["scheme"] == "railway"
    # no CGHS artefacts on a Railway claim
    assert "cghs" not in json.dumps(data).lower()


def test_roundtrip_preserves_money_and_source(tmp_path):
    store = ClaimStore(base_dir=tmp_path)
    claim = new_claim("cghs")
    claim.title = "roundtrip"
    claim.finance = FinancialSummary(
        service_amount=Decimal("1000.00"),
        authorization_amount=Decimal("990.00"),
        exact_department_sum=Decimal("999.56"),
        discrepancies=[Discrepancy(field="payer_split", printed_a="990.00",
                                   printed_b="991.00",
                                   detail="page-2 vs section total differ by Re 1")],
    )
    store.save(claim)
    loaded = store.load("cghs", claim.claim_id)
    assert isinstance(loaded, CGHSClaim)
    assert loaded.finance.service_amount == Decimal("1000.00")
    assert loaded.finance.exact_department_sum == Decimal("999.56")
    assert loaded.finance.discrepancies[0].printed_b == "991.00"
    # discrepancy preserved, printed values NOT altered
    assert loaded.finance.authorization_amount == Decimal("990.00")


def test_storage_separates_schemes(tmp_path):
    store = ClaimStore(base_dir=tmp_path)
    cghs = new_claim("cghs"); cghs.title = "cghs-draft"
    rail = new_claim("railway"); rail.title = "railway-draft"
    store.save(cghs)
    store.save(rail)
    assert {c["claim_id"] for c in store.list("cghs")} == {cghs.claim_id}
    assert {c["claim_id"] for c in store.list("railway")} == {rail.claim_id}
    # loading across schemes must fail (claim lives only in its own namespace)
    with pytest.raises((ValueError, FileNotFoundError)):
        store.load("railway", cghs.claim_id)
    # a claim whose class/scheme disagree must be rejected on save
    cghs.scheme = "railway"  # simulate a corrupted scheme field
    with pytest.raises(ValueError):
        store.save(cghs)
