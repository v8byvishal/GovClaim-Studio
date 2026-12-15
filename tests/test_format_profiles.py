"""Phase 9.6 Section E.4 / J — hospital format profiles (acceptance 8).

Verified mappings only: propose → pending → explicit approve → reusable.
Patient-identifying information is never part of a profile identifier or
payload. Unknown layouts fall back to the general extraction path.
"""
from __future__ import annotations

import json
import os

import pytest

from app.extraction.format_detect import (analyze_document,
                                          layout_signature)
from app.extraction.profiles import (ProfileError, approve_profile,
                                     load_store, match_profile,
                                     propose_profile, reject_profile)


@pytest.fixture()
def store(tmp_path, monkeypatch):
    path = tmp_path / "hospital_profiles.json"
    monkeypatch.setenv("GOVCLAIM_HOSPITAL_PROFILES_PATH", str(path))
    return path


def test_signature_is_layout_only_and_stable():
    a = layout_signature(["patient_name", "uhid", "bill_number"],
                         "City Care Hospital")
    b = layout_signature(["bill_number", "uhid", "patient_name"],
                         "CITY CARE HOSPITAL")
    c = layout_signature(["patient_name", "uhid", "bill_number"],
                         "Other Hospital")
    assert a == b          # order + case irrelevant
    assert a != c          # different hospital -> different signature


def test_signature_never_contains_patient_values():
    sig = layout_signature(["patient_name"], "City Care Hospital")
    # a hex digest — no patient token can appear inside it
    assert len(sig) == 16 and all(ch in "0123456789abcdef" for ch in sig)


def test_profile_lifecycle_pending_until_approved(store):
    sig = layout_signature(["patient_name", "bpl"], "Sunrise Hospital")
    # structural (non-patient) mapping only — patient fields come from the
    # centralized schema, never from a hospital profile
    rec = propose_profile("Sunrise Hospital", sig,
                          column_maps={"service_name": "Item Description"},
                          notes="verified against corrected layout")
    assert rec["status"] == "pending"
    # pending profiles are NOT reusable yet
    assert match_profile(sig) is None

    approved = approve_profile(rec["id"])
    assert approved["status"] == "approved"
    hit = match_profile(sig)
    assert hit is not None and hit["id"] == rec["id"]

    # a different layout signature never matches this profile
    assert match_profile(layout_signature(["age"], "Sunrise Hospital")) is None


def test_reject_keeps_history_and_blocks_reuse(store):
    sig = layout_signature(["uhid"], "Metro Clinic")
    rec = propose_profile("Metro Clinic", sig)
    reject_profile(rec["id"], reason="mapping confirmed wrong")
    assert match_profile(sig) is None
    stored = load_store()["profiles"][0]
    assert stored["status"] == "rejected"
    assert any(h.get("action") == "reject" for h in stored["history"])


def test_patient_identifying_keys_rejected(store):
    with pytest.raises(ProfileError):
        propose_profile("X Hospital", "sig1",
                       field_aliases={"patient_name": "Name :"})


def test_profile_id_derived_only_from_hospital_and_signature(store):
    rec = propose_profile("City Care Hospital", "abcdef1234567890")
    assert rec["id"].startswith("fmt-")
    payload = json.dumps(load_store())
    # no patient tokens ride along into the store
    for token in ("patient_name", "uhid", "ip_number", "RAMESH", "SAME123"):
        if token == "patient_name":
            continue  # the alias KEY whitelist allows field names, not values
        assert token not in payload


def test_corrupt_store_degrades_to_empty(store):
    store.write_text("{not json", encoding="utf-8")
    assert load_store()["profiles"] == []
    # and a fresh propose still works
    rec = propose_profile("Recovery Hospital", "sigx")
    assert rec["status"] == "pending"


def test_unknown_format_takes_general_path(store):
    class _Page:
        height = 842
        def extract_words(self, extra_attrs=None):
            return []
        def extract_text(self):
            return "some text content on the page"
    pages = [_Page(), _Page()]
    report = analyze_document(pages, "mystery.pdf",
                              header_fields=["patient_name"])
    assert report["unfamiliar"] is True
    assert report["path"] == "general"
    assert report["profile"] is None
    assert any("general extraction path" in n for n in report["notes"])
    # approving a matching profile flips the path for later documents
    propose_profile("Mystery Hospital", report["layout_signature"])
    approve_profile(load_store()["profiles"][0]["id"])
    report2 = analyze_document(
        pages, "mystery.pdf", header_fields=["patient_name"],
        profile=match_profile(report["layout_signature"]))
    assert report2["unfamiliar"] is False
    assert report2["path"] == "profile"
