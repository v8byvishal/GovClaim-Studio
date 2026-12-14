"""Phase 5 — CGHS rate matching and procedure-only ward calculation.

Hard rules (Phase 5 brief):

* The catalogue's three printed rate columns are preserved verbatim;
  ``base_rate_column`` stays ``None`` until the user explicitly confirms
  which column is the Semi-Private procedure base rate. Production
  calculation is therefore DISABLED: ``calculate_procedure_rate`` returns
  ``pending_confirmation`` with the three reference rates and no computed
  value unless an explicit column is passed by an authorised caller
  (tests / future confirmation wiring — never assumed here).
* Ward multipliers (General 1.10 / Semi-Private 1.00 / Private 1.15) apply
  ONLY to an approved mapping on a row classified as a procedure. They are
  never applied to medicines, injections, any pharmacy category, any
  consumable category, investigations, consultations, room rent or other
  services. The ±5% front-matter guideline and Fresh/New Empanelment rules
  are NOT implemented.
* Classification is deterministic and department-first: a medical keyword
  in an item name never makes an item a procedure. Uncertain rows stay
  ``review`` candidates. Original department and payer group are preserved.
* Catalogue matching order: exact CGHS code → verified exact description →
  normalized description / approved alias → similarity candidates for
  manual review ONLY. Fuzzy suggestions are never silently accepted, no
  rate is ever silently chosen (highest/lowest or otherwise), unmatched and
  conflicting rows are visibly flagged, and the original hospital
  description is never modified.
* All arithmetic uses Decimal / integer paise with the established
  rounding policy (``app.money``).
* Railway is completely separate: the matcher never reads CGHS records for
  Railway claims and fabricates nothing while the Railway catalogue is
  absent (status ``pending_catalogue``).
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Optional

from .catalogue import RATE_COLUMNS
from .duplicates import extract_form
from .money import money_str, parse_money, quantize_paise, to_paise

__all__ = [
    "WARD_MULTIPLIERS", "BASE_RATE_COLUMN", "VALID_BASE_COLUMNS",
    "classify_item", "classify_stats", "match_item", "match_extraction",
    "calculate_procedure_rate", "validate_rate_mappings",
    "FUZZY_THRESHOLD",
]

# ---------------------------------------------------------------------------
# Ward configuration — the ONLY multipliers that exist (procedures only)
# ---------------------------------------------------------------------------

WARD_MULTIPLIERS = {
    "general": Decimal("1.10"),
    "semi": Decimal("1.00"),
    "private": Decimal("1.15"),
}
WARD_LABELS = {"general": "General", "semi": "Semi-Private",
               "private": "Private"}

# The Semi-Private procedure base-rate column is NOT confirmed yet.
# Production calculations stay disabled until this is explicitly set to one
# of VALID_BASE_COLUMNS by a future, user-confirmed step. Nothing in this
# codebase sets it silently.
BASE_RATE_COLUMN: Optional[str] = None
VALID_BASE_COLUMNS = tuple(RATE_COLUMNS)   # rate_non_nabh / rate_nabh / rate_super_speciality

FUZZY_THRESHOLD = 0.72   # similarity suggestions only — never auto-applied

# ---------------------------------------------------------------------------
# Classification (department-first; keywords alone never prove procedure)
# ---------------------------------------------------------------------------

_PROC_DEPT = re.compile(r"procedure", re.I)
_CONSUMABLE_DEPTS = (
    ("cathlab consumable", "Cathlab Consumable"),
    ("ot consumable", "OT Consumable"),
    ("ward consumable", "Ward Consumable"),
)
_PHARMACY_DEPTS = (
    ("op pharmacy", "OP Pharmacy"),
    ("ip pharmacy", "IP Pharmacy"),
    ("ot pharmacy", "OT Pharmacy"),
)
_SERVICE_DEPTS = (
    ("consultation", "Consultation"),
    ("outsource investigation", "Investigation"),
    ("investigation", "Investigation"),
    ("profile", "Investigation"),
    ("room rent", "Room Rent"),
)
_OTHER_SERVICE_DEPTS = (
    ("equipment", "Other Service"),
    ("hospital services", "Other Service"),
    ("medical services", "Other Service"),
    ("package charges", "Other Service"),
    ("physiotherapy", "Other Service"),
)
_MEDICINE_FORMS = {
    "tablet", "capsule", "syrup", "suspension", "suppository", "ointment",
    "cream", "gel", "paste", "nebule", "solution", "drops", "spray",
    "inhaler", "patch", "granules", "sachet", "powder", "enema",
}

_CATEGORY_NOTE = {
    "Procedure": "procedure classification comes from the hospital's "
                 "Procedure department — confirm before any ward calculation",
}


def classify_item(item: dict) -> dict:
    """Deterministic row classification with confidence + reasons.

    Returns {"category", "confidence": confirmed|review, "review": bool,
    "reasons": [...], "department", "payer_group"}. Department and payer
    group of the source row are echoed unchanged.
    """
    dept = str(item.get("department") or "")
    section = str(item.get("section") or "")
    name = f"{item.get('item_name') or ''} {item.get('description_raw') or ''}"
    d = dept.lower()

    def _out(category: str, confidence: str, *reasons: str) -> dict:
        return {
            "category": category,
            "confidence": confidence,
            "review": confidence != "confirmed",
            "reasons": list(reasons),
            "department": dept,
            "payer_group": section,
        }

    # 1) pharmacy departments — refine by dosage form when evidence exists
    for key, label in _PHARMACY_DEPTS:
        if key in d:
            form = extract_form(name)
            if form == "injection":
                return _out("Injection", "confirmed",
                            f"department '{dept}' with dosage-form evidence "
                            "'injection'")
            if form in _MEDICINE_FORMS:
                return _out("Medicine", "confirmed",
                            f"department '{dept}' with dosage-form evidence "
                            f"'{form}'")
            return _out(label, "confirmed",
                        f"department '{dept}' (no dosage-form evidence — "
                        "dept label retained)")

    # 2) consumable departments
    for key, label in _CONSUMABLE_DEPTS:
        if key in d:
            return _out(label, "confirmed", f"department '{dept}'")

    # 3) services
    for key, label in _SERVICE_DEPTS:
        if key in d:
            return _out(label, "confirmed", f"department '{dept}'")

    # 4) procedure departments — ALWAYS review (dept evidence only; an item
    #    keyword alone would never produce this category)
    if _PROC_DEPT.search(dept):
        return _out("Procedure", "review",
                    f"department '{dept}' indicates a procedure",
                    _CATEGORY_NOTE["Procedure"])

    # 5) remaining known service departments
    for key, label in _OTHER_SERVICE_DEPTS:
        if key in d:
            return _out(label, "confirmed", f"department '{dept}'")

    # 6) unknown / missing department — review candidate, never a procedure
    return _out("Unclassified / Needs Review", "review",
                f"department '{dept or '∅'}' not recognised",
                "medical keywords alone never establish a procedure")


def classify_stats(classifications: list) -> dict:
    stats: dict = {}
    for c in classifications:
        cat = c["category"]
        stats.setdefault(cat, {"total": 0, "review": 0})
        stats[cat]["total"] += 1
        if c["review"]:
            stats[cat]["review"] += 1
    return stats


# ---------------------------------------------------------------------------
# Catalogue matching (deterministic tiers; candidates never auto-chosen)
# ---------------------------------------------------------------------------

def _norm(text: str) -> str:
    t = re.sub(r"(?<=\d)\.(?=\d)", "\x00", (text or "").upper())
    t = re.sub(r"[^A-Z0-9\x00]+", " ", t)
    return re.sub(r"\s+", " ", t).strip().replace("\x00", ".")


def _rates_of(record) -> dict:
    return {
        "rate_non_nabh": record.rate_non_nabh_raw,
        "rate_nabh": record.rate_nabh_raw,
        "rate_super_speciality": record.rate_super_speciality_raw,
    }


def _cand(record, similarity: Optional[float] = None) -> dict:
    c = {
        "code": record.code,
        "description": record.description,
        "speciality": record.speciality,
        "rates": _rates_of(record),
        "source_file": record.source_file,
        "source_page": record.source_page,
        "sr": record.sr,
    }
    if similarity is not None:
        c["similarity"] = round(similarity, 4)
    return c


def _build_index(catalogue) -> dict:
    """One-pass index (code lookup + normalized-description buckets)."""
    by_code: dict = {}
    by_norm: dict = {}
    records: list = []
    for r in catalogue:
        records.append(r)
        by_code[r.code] = r
        by_norm.setdefault(_norm(r.description), []).append(r)
    return {"by_code": by_code, "by_norm": by_norm, "records": records}


def match_item(item: dict, catalogue, approved_aliases: Optional[dict] = None,
               index: Optional[dict] = None) -> dict:
    """Match ONE hospital row against the catalogue, in the mandated order.

    approved_aliases maps normalized hospital description -> catalogue code
    (populated from previously approved manual mappings). Returns the
    ``match`` sub-structure: method/status/candidates/warnings/evidence.
    Never selects a rate; candidates keep all three rate columns.
    """
    approved_aliases = approved_aliases or {}
    desc = str(item.get("description_raw") or "")
    name = str(item.get("item_name") or "")
    code = str(item.get("service_code") or "").strip()
    n_desc, n_name = _norm(desc), _norm(name)

    idx = index if index is not None else _build_index(catalogue)
    by_code = idx["by_code"]
    by_norm = idx["by_norm"]
    records = idx["records"]

    warnings: list = []
    evidence: dict = {"hospital_description": desc,   # verbatim, unchanged
                      "normalized": n_desc}

    def _result(method, status, candidates, conf, *warns):
        return {
            "method": method,
            "status": status,
            "confidence": conf,
            "candidates": candidates,
            "warnings": list(warns),
            "evidence": evidence,
            "chosen_code": None,   # only a human approval may set this
        }

    # tier 1 — exact CGHS code, when reliably available
    code_rec = by_code.get(code)
    # tier 2 — verified exact description
    exact = [r for r in records
             if _norm(r.description) and _norm(r.description) == n_desc
             and r.description.strip().casefold() == desc.strip().casefold()] \
        if desc.strip() else []
    if not exact and desc.strip():
        exact = [r for r in records
                 if r.description.strip().casefold() == desc.strip().casefold()]

    # tier 3 — normalized description / approved alias
    norm_hits = list(by_norm.get(n_desc, [])) if n_desc else []
    alias_code = approved_aliases.get(n_desc) or approved_aliases.get(n_name)
    alias_rec = by_code.get(alias_code) if alias_code else None

    # cross-tier conflict detection (preserve everything, choose nothing)
    tier_codes = []
    if code_rec:
        tier_codes.append(code_rec.code)
    for r in exact:
        tier_codes.append(r.code)
    for r in norm_hits:
        tier_codes.append(r.code)
    if alias_rec:
        tier_codes.append(alias_rec.code)
    distinct = sorted(set(tier_codes))

    if len(distinct) > 1:
        warnings.append(
            "conflicting catalogue matches: " + ", ".join(distinct) +
            " — all candidates preserved, no rate chosen")
        cands = []
        for r in [code_rec] + exact + norm_hits + ([alias_rec] if alias_rec else []):
            if r and r.code not in {c["code"] for c in cands}:
                cands.append(_cand(r))
        res = _result("conflict", "conflict", cands, "review",
                      *warnings)
        return res

    if code_rec:
        evidence["matched_field"] = "service_code"
        evidence["matched_value"] = code
        if exact or norm_hits or alias_rec:
            # same record via more than one tier is fine; disagreement on the
            # SAME code would have been caught above
            pass
        return _result("exact_code", "matched", [_cand(code_rec)], "high",
                       *warnings)

    if exact:
        if len({r.code for r in exact}) > 1:
            warnings.append("multiple exact description matches: " +
                            ", ".join(sorted({r.code for r in exact})) +
                            " — preserved as candidates, no rate chosen")
            return _result("conflict", "conflict",
                           [_cand(r) for r in exact], "review", *warnings)
        evidence["matched_field"] = "description_exact"
        evidence["matched_value"] = exact[0].description
        return _result("exact_description", "matched",
                       [_cand(exact[0])], "high", *warnings)

    if len({r.code for r in norm_hits}) > 1:
        warnings.append(
            "normalized description matches multiple catalogue codes: " +
            ", ".join(sorted({r.code for r in norm_hits})) +
            " — preserved as candidates, no rate chosen")
        return _result("conflict", "conflict",
                       [_cand(r) for r in norm_hits], "review", *warnings)
    if norm_hits:
        evidence["matched_field"] = "description_normalized"
        evidence["matched_value"] = n_desc
        return _result("normalized_description", "matched",
                       [_cand(norm_hits[0])], "medium", *warnings)

    if alias_rec:
        evidence["matched_field"] = "approved_alias"
        evidence["matched_value"] = n_desc
        evidence["alias_target"] = alias_rec.code
        return _result("approved_alias", "matched",
                       [_cand(alias_rec)], "medium", *warnings)

    # tier 4 — similarity: candidate suggestions for MANUAL review only
    from difflib import SequenceMatcher
    probe = n_name or n_desc
    scored = []
    if probe:
        plen = len(probe)
        for r in records:
            rd = _norm(r.description)
            # cheap length gate before the quadratic ratio() call
            if SequenceMatcher(None, probe, rd).real_quick_ratio() < \
                    FUZZY_THRESHOLD:
                continue
            if SequenceMatcher(None, probe, rd).quick_ratio() < \
                    FUZZY_THRESHOLD:
                continue
            s = SequenceMatcher(None, probe, rd).ratio()
            if s >= FUZZY_THRESHOLD:
                scored.append((s, r))
    scored.sort(key=lambda x: (-x[0], x[1].sr))
    if scored:
        top = scored[:3]
        warnings.append(
            f"similarity suggestion (≥{FUZZY_THRESHOLD}) — manual review "
            "required; never auto-applied")
        return _result("similarity", "candidate",
                       [_cand(r, s) for s, r in top], "low", *warnings)

    warnings.append(
        "unmatched — no catalogue mapping established; no CGHS rate "
        "will be assigned")
    return _result("none", "unmatched", [], "none", *warnings)


def _is_procedure(classification: dict) -> bool:
    return classification["category"] == "Procedure"


def match_extraction(extraction: dict, catalogue,
                     rate_mappings: Optional[list] = None,
                     ward: str = "semi") -> dict:
    """Classify every row and match procedure rows to the CGHS catalogue.

    Stateless: returns display/preview records; nothing is stored and no
    rate is approved. ``rate_mappings`` (from a saved claim) annotates
    records with the human's prior approvals.
    """
    if not isinstance(extraction, dict):
        raise TypeError("extraction must be a dict")
    if ward not in WARD_MULTIPLIERS:
        raise ValueError(f"unknown ward: {ward!r}")

    approved = {}
    mapping_by_ref = {}
    for m in (rate_mappings or []):
        if not isinstance(m, dict):
            continue
        if m.get("status") == "approved":
            nd = _norm(m.get("hospital_description") or "")
            if nd and m.get("catalogue_code"):
                approved[nd] = m["catalogue_code"]
            ref = m.get("item_ref") or {}
            mapping_by_ref[(ref.get("dept_index"), ref.get("item_index"))] = m

    all_classifications = []
    items_out = []
    index = _build_index(catalogue)
    stats = {
        "items_total": 0,
        "procedures": 0,
        "matched_exact_code": 0,
        "matched_exact_description": 0,
        "matched_normalized": 0,
        "matched_approved_alias": 0,
        "candidate_similarity": 0,
        "conflict": 0,
        "unmatched": 0,
        "mapping_required": 0,
        "approved_mappings": 0,
        "rejected_mappings": 0,
        "ward_calculated": 0,
        "pending_confirmation": 0,
    }

    departments = extraction.get("departments") or []
    for dept_idx, dept in enumerate(departments):
        for item_idx, item in enumerate(dept.get("items") or []):
            stats["items_total"] += 1
            cls = classify_item(item)
            all_classifications.append(cls)
            if not _is_procedure(cls):
                continue
            stats["procedures"] += 1
            ref = {"dept_index": dept_idx, "item_index": item_idx,
                   "department": cls["department"],
                   "section": cls["payer_group"],
                   "sl_no": item.get("sl_no") or "",
                   "source_page": item.get("source_page")}
            mrec = match_item(item, catalogue, approved, index=index)
            key = (dept_idx, item_idx)
            stored = mapping_by_ref.get(key)
            mapping = None
            if stored:
                mapping = {
                    "catalogue_code": stored.get("catalogue_code"),
                    "catalogue_description": stored.get("catalogue_description"),
                    "method_at_approval": stored.get("method"),
                    "status": stored.get("status"),
                    "approved_at": stored.get("approved_at"),
                    "approved_by": stored.get("approved_by"),
                    "history": stored.get("history") or [],
                    "candidates": stored.get("candidates") or mrec["candidates"],
                }
                if stored.get("status") == "approved":
                    stats["approved_mappings"] += 1
                elif stored.get("status") == "rejected":
                    stats["rejected_mappings"] += 1

            method_key = {"exact_code": "matched_exact_code",
                          "exact_description": "matched_exact_description",
                          "normalized_description": "matched_normalized",
                          "approved_alias": "matched_approved_alias",
                          "similarity": "candidate_similarity",
                          "conflict": "conflict",
                          "none": "unmatched"}.get(mrec["method"])
            if method_key and not stored:
                stats[method_key] += 1
            if not stored and mrec["status"] in ("unmatched", "candidate",
                                                 "conflict"):
                stats["mapping_required"] += 1

            # calculation preview (NEVER a production calculation while the
            # base-rate column is unconfirmed)
            rec = None
            if mapping and mapping["status"] == "approved":
                try:
                    rec = catalogue.get(mapping["catalogue_code"])
                except KeyError:
                    rec = None
            calc = calculate_procedure_rate(
                rec, ward=ward, category=cls["category"],
                qty=item.get("qty"), billed_amount=item.get("amount"),
                approved_mapping=bool(mapping and
                                      mapping["status"] == "approved"),
                catalogue_record_for_reference=rec,
                candidates=mrec["candidates"])
            if calc["status"] == "calculated":
                stats["ward_calculated"] += 1
            elif calc["status"] == "pending_confirmation":
                stats["pending_confirmation"] += 1

            items_out.append({
                "ref": ref,
                "hospital": {
                    "description_raw": item.get("description_raw") or "",
                    "item_name": item.get("item_name") or "",
                    "service_code": item.get("service_code") or "",
                    "hsn": item.get("hsn") or "",
                    "pmis_reference": item.get("pmis_reference") or "",
                    "qty": item.get("qty"),
                    "unit_rate": item.get("unit_rate"),
                    "amount": item.get("amount"),
                },
                "classification": cls,
                "match": mrec,
                "mapping": mapping,
                "calculation": calc,
            })

    return {
        "base_rate_column": BASE_RATE_COLUMN,
        "production_enabled": BASE_RATE_COLUMN is not None,
        "rate_columns": list(VALID_BASE_COLUMNS),
        "ward": ward,
        "ward_multiplier": str(WARD_MULTIPLIERS[ward]),
        "ward_label": WARD_LABELS[ward],
        "stats": stats,
        "classification_stats": classify_stats(all_classifications),
        "items": items_out,
        "note": ("Semi-Private procedure base-rate column not confirmed — "
                 "production calculations disabled; three catalogue rates "
                 "shown as reference only"),
    }


# ---------------------------------------------------------------------------
# Ward calculation (procedure-only; disabled until column confirmation)
# ---------------------------------------------------------------------------

def calculate_procedure_rate(catalogue_record, *, ward: str, category: str,
                             qty=None, billed_amount=None,
                             approved_mapping: bool = False,
                             base_rate_column: Optional[str] = ...,
                             catalogue_record_for_reference=None,
                             candidates=None) -> dict:
    """Procedure-only ward calculation.

    * ``category != "Procedure"`` → ``not_applicable`` (multiplier refused).
    * no approved mapping → ``mapping_required`` (no rate assigned).
    * ``base_rate_column`` omitted → module ``BASE_RATE_COLUMN`` (None in
      production) → ``pending_confirmation`` with the three reference rates
      and NO computed value. Nothing in this codebase confirms the column.
    """
    if base_rate_column is ...:
        base_rate_column = BASE_RATE_COLUMN
    ref_rec = catalogue_record or catalogue_record_for_reference
    ref_rates = _rates_of(ref_rec) if ref_rec is not None else None
    if ref_rates is None and candidates:
        ref_rates = candidates[0].get("rates")
        cand_note = ("reference rates from first CANDIDATE — not approved"
                     if candidates else "")
    else:
        cand_note = ""

    out = {
        "status": "pending_confirmation",
        "ward": ward,
        "ward_label": WARD_LABELS.get(ward, ward),
        "ward_multiplier": str(WARD_MULTIPLIERS.get(ward, "")),
        "base_rate_column": None,
        "base_rate": None,
        "reference_rates": ref_rates,
        "ward_adjusted_rate": None,
        "calculated_amount": None,
        "billed_amount": (money_str(parse_money(str(billed_amount)))
                          if billed_amount not in (None, "") else None),
        "difference": None,
        "approved_mapping": approved_mapping,
        "note": "",
    }

    if category != "Procedure":
        out["status"] = "not_applicable"
        out["reference_rates"] = None
        out["ward_multiplier"] = None
        out["note"] = ("ward multipliers apply only to identified "
                       "procedures — never to this row's category")
        return out
    if not approved_mapping:
        out["status"] = "mapping_required"
        out["reference_rates"] = None   # candidates' rates stay in match.candidates
        out["note"] = ("no approved catalogue mapping — no CGHS rate is "
                       "assigned to this item")
        return out
    if base_rate_column is None:
        out["status"] = "pending_confirmation"
        out["note"] = ("Semi-Private base-rate column not confirmed — "
                       "final calculated rate pending; the three catalogue "
                       "rates are reference values only" + (
                           f"; {cand_note}" if cand_note else ""))
        return out
    if base_rate_column not in VALID_BASE_COLUMNS:
        raise ValueError(f"invalid base rate column: {base_rate_column!r}")

    # explicit confirmed column (only via authorised call — never defaulted)
    base = parse_money(str(getattr(ref_rec, f"{base_rate_column}_raw")))
    mult = WARD_MULTIPLIERS[ward]
    ward_rate = quantize_paise(base * mult)
    out["base_rate_column"] = base_rate_column
    out["base_rate"] = money_str(base)
    out["ward_adjusted_rate"] = money_str(ward_rate)
    if qty not in (None, ""):
        amount = quantize_paise(ward_rate * Decimal(str(qty)))
        out["calculated_amount"] = money_str(amount)
        if billed_amount not in (None, ""):
            billed = parse_money(str(billed_amount))
            out["difference"] = money_str(
                Decimal(to_paise(billed)) / Decimal(100) - amount)
    out["status"] = "calculated"
    out["note"] = ("explicitly confirmed base column + approved mapping + "
                   "procedure category")
    return out


# ---------------------------------------------------------------------------
# Save-time validation of manual mappings (loud, never silent)
# ---------------------------------------------------------------------------

def validate_rate_mappings(extraction: Optional[dict], catalogue,
                           mappings: list) -> list:
    """Re-validate stored manual mappings against a fresh deterministic
    match. A mapping whose code is no longer among the item's candidates
    fails the save instead of silently persisting an impossible approval."""
    if not isinstance(mappings, list):
        raise ValueError("rate_mappings must be a list")
    if not mappings:
        return []
    if not isinstance(extraction, dict):
        raise ValueError("rate_mappings require the extraction snapshot")

    def _fresh(maps: list) -> dict:
        return match_extraction(extraction, catalogue, rate_mappings=maps)

    # Pass 1 — evidence WITHOUT any stored mapping: a mapping whose code is
    # already a candidate needs no alias contribution from anyone.
    base = _fresh([])
    base_by_ref = {(i["ref"]["dept_index"], i["ref"]["item_index"]): i
                   for i in base["items"]}

    def _require(item, code, ctx: str):
        allowed = {c["code"] for c in item["match"]["candidates"]}
        if not allowed:
            raise ValueError(
                f"{ctx}: mapping {code} has no current match evidence")
        if code not in allowed:
            raise ValueError(
                f"{ctx}: approved mapping {code} is not among the current "
                "candidates for this item")

    out = []
    for idx, m in enumerate(mappings):
        if not isinstance(m, dict):
            raise ValueError("rate_mappings entries must be objects")
        ref = m.get("item_ref") or {}
        key = (ref.get("dept_index"), ref.get("item_index"))
        item = base_by_ref.get(key)
        if item is None:
            raise ValueError(
                "rate mapping refers to a row that is not a matched "
                "procedure in this extraction")
        if m.get("status") == "approved":
            code = m.get("catalogue_code")
            if not code:
                raise ValueError("approved mapping without catalogue_code")
            if code in {c["code"] for c in item["match"]["candidates"]}:
                _require(item, code, "independent evidence")
            else:
                # alias-tier evidence: must come from OTHER mappings, never
                # from this mapping itself (a forged mapping must not be
                # able to validate its own code)
                others = [x for i, x in enumerate(mappings) if i != idx]
                fresh = _fresh(others)
                other = next((i for i in fresh["items"]
                              if (i["ref"]["dept_index"],
                                  i["ref"]["item_index"]) == key), None)
                if other is None:
                    raise ValueError(
                        f"approved mapping {code} has no current match "
                        "evidence")
                _require(other, code, "alias evidence from other mappings")
        out.append(dict(m))
    return out
