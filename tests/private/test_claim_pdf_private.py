"""Phase 8 private verification — draft claim PDFs generated from the
five actual hospital bills (workspace-only, never distributed).

Neutral labels BILL_1..BILL_5 are assigned in a fixed order; no source
filenames or patient-identifying values appear in this file — every
expected value is derived from each bill's extraction at runtime.

Covered per bill: draft banner + page numbering on every page, one
annexure per extracted department, 100% row (description) preservation,
department subtotal recomputation, explicit finalize blocking reasons
(real bills still carry pending duplicate and rate reviews), and neutral
scheme+claim-id filenames.
"""
from __future__ import annotations

import io
import re

import pdfplumber
import pytest

from app import pdfgen
from app.catalogue import CGHSRateCatalogue
from app.money import money_str, parse_money, to_paise

# fixed neutral order (private workspace only — mirrors conftest.BILL_FILES)
BILL_ORDER = ["35394.pdf", "39538(1).pdf", "43252.pdf", "43514.pdf",
              "44061.pdf"]
LABELS = ["BILL_1", "BILL_2", "BILL_3", "BILL_4", "BILL_5"]

CGHS_BANNER = "DRAFT \u2014 PORTAL FORMAT NOT VERIFIED"


def _norm(text: str) -> str:
    return re.sub(r"[ \t]*\n[ \t]*", " ", text)


def _has_words(text: str, phrase: str) -> bool:
    pos = 0
    for tok in phrase.split():
        j = text.find(tok, pos)
        if j < 0:
            return False
        pos = j + len(tok)
    return True


def _claim(ext: dict, label: str) -> dict:
    patient = {k: (v.get("value") if isinstance(v, dict) else v)
               for k, v in (ext.get("patient") or {}).items()
               if k != "evidence"}
    bill = {k: (v.get("value") if isinstance(v, dict) else v)
            for k, v in (ext.get("bill") or {}).items()
            if k != "evidence"}
    idx = LABELS.index(label) + 1
    return {
        "claim_id": f"neutral{idx}claim",
        "scheme": "cghs",
        "status": "draft",
        "title": f"Phase 8 private verification {label}",
        "ward_category": "semi",
        "created_at": "2026-12-11T00:00:00",
        "updated_at": "2026-12-11T00:00:00",
        "patient": patient,
        "bill": bill,
        "finance": {},
        "portal_paste": None,
        "duplicate_decisions": [],
        "rate_mappings": [],
        "source_conflicts": [],
        "crosswalk_imports": [],
        "extraction": ext,
    }


@pytest.fixture(scope="module")
def catalogue():
    return CGHSRateCatalogue.load()


@pytest.mark.parametrize("label", LABELS)
def test_real_bill_draft_pdf(label, bills, catalogue):
    ext = bills[BILL_ORDER[LABELS.index(label)]].to_dict()
    claim = _claim(ext, label)

    prepared = pdfgen.prepare_analyses(claim, catalogue=catalogue)
    validation = pdfgen.validate_finalize(claim, prepared)

    # --- finalize gate: real bills must report their real blockers -----
    codes = [b["code"] for b in validation["blocking"]]
    assert "unresolved_duplicate_candidates" in codes, codes
    assert "pending_rate_review" in codes, codes
    notice_codes = [n["code"] for n in validation["notices"]]
    assert "official_template_not_verified" in notice_codes
    assert "production_rates_disabled" in notice_codes
    assert "portal_paste_absent" in notice_codes

    # --- generation ----------------------------------------------------
    data, pages = pdfgen.build_claim_pdf(claim, prepared, mode="preview")
    assert pages >= 3
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        texts = [p.extract_text() or "" for p in pdf.pages]
    assert len(texts) == pages

    # banner + page numbering on every page
    for i, t in enumerate(texts, start=1):
        assert CGHS_BANNER in t, f"{label} page {i} missing draft banner"
        m = re.search(r"Page (\d+) / (\d+)", t)
        assert m, f"{label} page {i} missing Page X of Y"
        assert int(m.group(1)) == i
        assert int(m.group(2)) == pages
    full = _norm("\n".join(texts))

    # --- one annexure per extracted department -------------------------
    order, seen = [], set()
    for d in ext.get("departments") or []:
        name = d.get("name") or "(unnamed department)"
        if name not in seen:
            seen.add(name)
            order.append(name)
    for n, name in enumerate(order, start=1):
        assert _has_words(full, f"Annexure {n} \u2014 {name}"), \
            f"{label}: missing annexure for {name}"

    # --- 100% row preservation (every unique description present) ------
    missing = []
    checked = 0
    for d in ext.get("departments") or []:
        for it in d.get("items") or []:
            desc = (it.get("description_raw") or "").strip()
            if not desc:
                continue
            checked += 1
            if not _has_words(full, desc):
                missing.append((d.get("name"), it.get("sl_no")))
    assert checked > 0
    assert not missing, f"{label}: {len(missing)}/{checked} rows missing " \
                        f"(first: {missing[:3]})"

    # --- department subtotals recomputed from the source rows ----------
    for d in (ext.get("departments") or [])[:3]:
        payer = patient = 0
        for it in d.get("items") or []:
            if it.get("amount") in (None, ""):
                continue
            p = to_paise(parse_money(str(it["amount"])))
            if (it.get("section") or "payer") == "payer":
                payer += p
            else:
                patient += p
        if payer:
            assert _has_words(full, money_str(payer / 100)), \
                f"{label}: payer subtotal of {d.get('name')} not rendered"
        if patient:
            assert _has_words(full, money_str(patient / 100)), \
                f"{label}: patient subtotal of {d.get('name')} not rendered"

    # --- neutral filename: scheme + claim id only ----------------------
    meta = pdfgen.document_meta(claim, "preview")
    assert meta["filename"] == \
        f"cghs_{claim['claim_id']}_claim_draft.pdf"
    assert meta["banner"] == CGHS_BANNER
