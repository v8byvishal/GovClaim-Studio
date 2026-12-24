"""Deterministic government-bill section classification for extracted rows.

Classifies an extracted hospital line item into a reviewable government bill
section while preserving the ORIGINAL source department and row order.

Priority order is deliberate:

1. Pharmacy / Consumables / Investigations are checked BEFORE ICU / Ward so
   ICU pharmacy, ICU consumables and ICU labs are NEVER merged with ICU
   accommodation.
2. "Room Rent" is NOT blindly treated as ward rent: when the description
   mentions ICU/HDU/CCU/OT/nursery/isolation, the row is flagged for review
   instead of being silently assigned to Ward Charges.
3. Nothing here computes a rate, applies a multiplier, or approves a CGHS code.
"""
from __future__ import annotations

import re
from typing import Optional

__all__ = ["SECTIONS", "LEADING_ORDER", "classify_section", "section_rank"]

SECTIONS = (
    "ICU / HDU",
    "Ward Charges",
    "Consultation Charges",
    "Investigations",
    "Pharmacy",
    "Consumables",
    "Cathlab / OT",
    "Other Hospital Charges",
)

LEADING_ORDER = (
    "ICU / HDU",
    "Ward Charges",
    "Consultation Charges",
)

_PHARMACY_DEPT = re.compile(
    r"pharmac|drug|dispens|medicine|medication|pharma", re.I)
_CONSUMABLE_DEPT = re.compile(
    r"consumable|disposable|surgical\s+(?:item|store)|ot\s+consum", re.I)
_INVESTIGATION_DEPT = re.compile(
    r"laborator|patholog|radiolog|imaging|ultrasound|sonograph|"
    r"\bx[- ]?ray\b|\bct\b|\bmri\b|\becg\b|\b echoes?\b|diagnostic|"
    r"nucleus\s+med|histopath|microbiology|biochemistry", re.I)
_ICU_DEPT = re.compile(
    r"\bicu\b|\bccu\b|\bhdu\b|\bpicu\b|\bmicu\b|\bnicu\b|intensive\s+care|"
    r"high\s+dependency", re.I)
_WARD_DEPT = re.compile(
    r"^ward\b|\bward\s+charg|room\s+rent|room\s+charg|accommodation|"
    r"bed\s+charg|in[- ]patient\s+room", re.I)
_CONSULT_DEPT = re.compile(
    r"consult|opd|visiting\s+(?:consultant|doctor)|physician\s+charge", re.I)
_CATH_OT_DEPT = re.compile(
    r"cath\s*lab|cathlab|operation\s+theatre|\bot\b\s*(?:charg|consum|bill)|"
    r"surgical\s+theatre|procedure\s+room", re.I)

_PHARMACY_DESC = re.compile(
    r"\b(tablet|cap(?:sule)?|syrup|injection|inj\.|ampoule|vial|suspension|"
    r"ointment|cream|drops|infusion|drug|medicine|patch)\b", re.I)
_CONSUMABLE_DESC = re.compile(
    r"\b(gloves|syringe|needle|catheter|gauze|dressing|suture|blade|"
    r"disposable|stent|implant|iol|intraocular|intra-ocular|lens|"
    r"cannula|trocar|drape|mask|tubing|bone\s+cement|prosthesis|"
    r"valve|mesh|clip|surgical\s+consumable)\b", re.I)
_PHARMACY_DESC_TEXT = re.compile(
    r"\b(pharmacy|pharmaceutical|medicines?|drugs?|tablet|syrup)\b", re.I)
_INVESTIGATION_DESC = re.compile(
    r"\b(routine|profile|assay|test|scan|sonography|ultrasound|"
    r"x[- ]?ray|mri|ct\s+scan|ecg|echo|biopsy|culture|microscopy|"
    r"blood\s+(?:count|sugar|gas)|urine|histopath)\b", re.I)
_ICU_DESC = re.compile(
    r"(\bicu\b|\bccu\b|\bhdu\b|\bpicu\b|\bmicu\b|\bnicu\b|"
    r"intensive\s+care|high\s+dependency).{0,60}"
    r"(charge|bed|rent|room|admission|per\s+day|day)|"
    r"(charge|bed|rent|room|per\s+day).{0,40}"
    r"(\bicu\b|\bccu\b|\bhdu\b|intensive\s+care|high\s+dependency)", re.I)
_WARD_DESC = re.compile(
    r"\b(ward\s+charg|room\s+rent|room\s+charg|bed\s+charg|"
    r"per\s+day\s+ward|general\s+ward|semi[- ]private\s+ward|private\s+ward)\b",
    re.I)
_CONSULT_DESC = re.compile(
    r"\b(consultation|consultant\s+(?:fee|visit)|opd\s+charge|"
    r"visiting\s+consultant|follow[- ]up\s+visit)\b", re.I)
_AMBIGUOUS_ROOM = re.compile(
    r"\b(icu|hdu|ccu|picu|micu|nicu|ot|operation\s+theatre|theatre|"
    r"nursery|isolation|delivery|labour)\b", re.I)


def classify_section(department: str = "", description: str = "",
                     section: str = "payer") -> dict:
    """Return a deterministic classification with review evidence.

    ``section`` is the original payer/patient_payable group from the source
    PDF; it is echoed unchanged and never merged with another payer group.
    """
    dept = str(department or "").strip()
    desc = str(description or "").strip()
    text = f"{dept} {desc}".strip()

    def out(label: str, confidence: str, reasons: list, review: bool = False,
            note: str = "") -> dict:
        return {
            "section": label,
            "source_department": dept,
            "payer_section": section,
            "confidence": confidence,
            "review": bool(review or confidence != "high"),
            "reasons": reasons,
            "note": note,
        }

    # 1. Pharmacy / consumables / investigations always take priority over
    #    ICU / Ward department labels (never merge ICU pharmacy with ICU bed).
    if _PHARMACY_DEPT.search(dept):
        return out("Pharmacy", "high", [f"department '{dept}' identifies pharmacy"])
    if _CONSUMABLE_DEPT.search(dept):
        return out("Consumables", "high",
                   [f"department '{dept}' identifies consumables"])
    if (_PHARMACY_DESC.search(desc) or _PHARMACY_DESC_TEXT.search(desc)) \
            and not _INVESTIGATION_DEPT.search(dept) and not _WARD_DESC.search(desc):
        return out("Pharmacy", "medium",
                   ["dosage-form wording in item description"], review=True,
                   note="inferred from description only — confirm department")
    if _CONSUMABLE_DESC.search(desc) and not _INVESTIGATION_DEPT.search(dept):
        return out("Consumables", "medium",
                   ["consumable wording in item description"], review=True,
                   note="inferred from description only — confirm department")
    if _INVESTIGATION_DEPT.search(dept):
        return out("Investigations", "high",
                   [f"department '{dept}' identifies investigations"])
    if _INVESTIGATION_DESC.search(desc) and not _WARD_DEPT.search(dept):
        return out("Investigations", "medium",
                   ["investigation wording in item description"], review=True,
                   note="inferred from description only — confirm department")

    # 2. Ambiguous Room Rent with ICU/OT/nursery context is flagged BEFORE
    #    ICU/Ward assignment — never silently treated as ward or ICU rent.
    if (_AMBIGUOUS_ROOM.search(text) and _WARD_DEPT.search(text)
            and not _ICU_DEPT.search(dept)):
        return out("Other Hospital Charges", "low",
                   ["Room Rent wording with ICU/OT/nursery/isolation context"],
                   review=True,
                   note="Do not assume this Room Rent is ward rent — confirm manually")

    # 3. ICU / HDU accommodation (not pharmacy/consumables/labs).
    #    A department heading alone never proves a row is ICU accommodation —
    #    require accommodation wording in the description or flag for review.
    if _ICU_DESC.search(desc):
        return out("ICU / HDU", "high",
                   ["description identifies ICU/HDU accommodation charge"])
    if _ICU_DEPT.search(dept) and not _WARD_DEPT.search(dept):
        if re.search(r"\b(charge|bed|rent|room|per\s+day|admission)\b", desc, re.I):
            return out("ICU / HDU", "medium",
                       [f"department '{dept}' + accommodation wording"],
                       review=True,
                       note="ICU department row — confirm it is accommodation, "
                            "not a medicine/consumable/investigation")
        return out("ICU / HDU", "low",
                   [f"department '{dept}' only; no accommodation wording"],
                   review=True,
                   note="Department heading alone — do not assume ICU "
                        "accommodation; confirm manually")

    # 4. Ward / Room Rent. Bare Room Rent is never silently treated as ward.
    if _WARD_DEPT.search(dept):
        if re.search(r"\bward\b", dept, re.I) and not _AMBIGUOUS_ROOM.search(text):
            return out("Ward Charges", "high",
                       [f"department '{dept}' identifies ward charges"])
        return out("Ward Charges", "medium",
                   [f"department '{dept}' — room/accommodation wording"],
                   review=True,
                   note="Room Rent / accommodation — confirm whether ordinary "
                        "ward rent before classifying")
    if _WARD_DESC.search(desc):
        return out("Ward Charges", "medium",
                   ["description identifies ward/room charge"], review=True,
                   note="Confirm whether this is ordinary ward accommodation")

    # 4. Consultation.
    if _CONSULT_DEPT.search(dept):
        return out("Consultation Charges", "high",
                   [f"department '{dept}' identifies consultation"])
    if _CONSULT_DESC.search(desc):
        return out("Consultation Charges", "medium",
                   ["description identifies consultation"], review=True)

    # 5. Cathlab / OT.
    if _CATH_OT_DEPT.search(dept):
        return out("Cathlab / OT", "high",
                   [f"department '{dept}' identifies Cathlab/OT"])
    if re.search(r"\b(cathlab|cath\s+lab|operation\s+theatre|ot\s+charge)\b",
                 desc, re.I):
        return out("Cathlab / OT", "medium",
                   ["description identifies Cathlab/OT"], review=True)

    return out("Other Hospital Charges", "low",
               ["no authoritative section evidence in department or description"],
               review=True,
               note="Unclassified hospital charge — review manually")


def section_rank(section: str) -> int:
    """Required government bill order: ICU/HDU, Ward, Consultation, then
    remaining sections in original source order (rank 3)."""
    return LEADING_ORDER.index(section) if section in LEADING_ORDER else 3
