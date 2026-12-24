"""CGHS rate matching and procedure-only direct ward master-rate calculation.

Hard rules:

* The 2,594-record CGHS master catalogue is imported from the three ward
  XLSX workbooks. Each record carries the verbatim raw rate for General,
  Semi-Private and Private; plain-numeric cells have a Decimal value and
  non-numeric cells (Unlisted / GST / malformed) have ``None`` plus a
  status requiring manual review — never silently coerced.
* NO multiplier and NO base-rate column exist: the selected ward's master
  workbook rate is used directly. Rates apply ONLY to an approved mapping
  on a row classified as a procedure. They are never applied to medicines,
  injections, any pharmacy category, any consumable category,
  investigations, consultations, room rent or other services. The ±5%
  guideline and Fresh/New Empanelment rules are NOT implemented.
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

from .catalogue import RATE_COLUMNS, WARD_TO_COLUMN
from .duplicates import extract_form
from .money import money_str, parse_money, quantize_paise, to_paise
from .qty import QuantityValidationError, parse_payable_qty

__all__ = [
    "WARD_LABELS", "WARD_RATE_COLUMNS", "QuantityValidationError",
    "parse_payable_qty",
    "classify_item", "classify_stats", "match_item", "match_extraction",
    "calculate_procedure_rate", "validate_rate_mappings",
    "FUZZY_THRESHOLD",
    # Crosswalk workbench
    "CROSSWALK_COLUMNS", "search_catalogue", "parse_crosswalk_csv",
    "build_import_preview", "apply_import_rows", "export_mappings_csv",
    "crosswalk_coverage",
]

# ---------------------------------------------------------------------------
# Ward configuration — direct master rate columns, NO multipliers
# ---------------------------------------------------------------------------

WARD_LABELS = {"general": "General", "semi": "Semi-Private",
               "private": "Private"}
WARD_RATE_COLUMNS = {k: WARD_TO_COLUMN[k]
                     for k in ("general", "semi", "private")}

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
    """Return original rate strings verbatim, keyed by column.

    Railway records keep the user's own original headers (``rates`` dict).
    CGHS records expose the three ward master rate columns directly.
    Nothing is renamed, selected or computed here.
    """
    rates = record.get("rates") if isinstance(record, dict) \
        else getattr(record, "rates", None)
    if isinstance(rates, dict):
        return dict(rates)
    if isinstance(record, dict):
        return {col: record.get(f"{col}_raw", "") for col in RATE_COLUMNS}
    return {col: getattr(record, f"{col}_raw", "") for col in RATE_COLUMNS}


def _rate_statuses_of(record) -> dict:
    """CGHS per-ward raw rate statuses (empty for Railway records)."""
    if isinstance(record, dict):
        return {col: record.get(f"{col}_status", "numeric")
                for col in RATE_COLUMNS} \
            if any(f"{col}_status" in record for col in RATE_COLUMNS) else {}
    if hasattr(record, "rate_general_status"):
        return {col: getattr(record, f"{col}_status", "numeric")
                for col in RATE_COLUMNS}
    return {}


def _cand(record, similarity: Optional[float] = None) -> dict:
    c = {
        "code": record.code,
        "description": record.description,
        "speciality": record.speciality,
        "rates": _rates_of(record),
        "rate_statuses": _rate_statuses_of(record),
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
    if ward not in WARD_RATE_COLUMNS:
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
        if ref.get("dept_index") is not None and \
                ref.get("item_index") is not None:
            mapping_by_ref[(ref.get("dept_index"),
                            ref.get("item_index"))] = m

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
        "rate_review_required": 0,
        "rate_unavailable": 0,
        "quantity_invalid": 0,
    }
    quantity_errors = []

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
                # Phase 6: expose the FULL stored crosswalk record (reason,
                # version, rates snapshot, bill reference, import
                # provenance, complete history) — Phase 5 kept a subset
                mapping = dict(stored)
                mapping.setdefault(
                    "candidates", stored.get("candidates") or
                    mrec["candidates"])
                mapping["method_at_approval"] = stored.get("method")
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

            # direct ward master-rate calculation (procedure + approved
            # mapping + plain-numeric master rate only)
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
            elif calc["status"] in ("rate_review_required",
                                    "rate_unavailable", "quantity_invalid"):
                stats[calc["status"]] += 1
            if calc["status"] == "quantity_invalid":
                quantity_errors.append({
                    "dept_index": dept_idx,
                    "item_index": item_idx,
                    "sl_no": item.get("sl_no") or "",
                    "hospital_description": item.get("item_name") or
                                            item.get("description_raw") or "",
                    "qty": item.get("qty"),
                    "message": calc["note"],
                })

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
                "flags": [],
            })

    # Phase 6 — crosswalk flags (deterministic, from the data itself):
    #   multi_candidate  : more than one catalogue candidate — explicit
    #                      review required, nothing auto-picked
    #   match_conflict   : match tiers disagree — all candidates kept
    #   shared_code      : >=2 hospital items carry the same approved or
    #                      pending CGHS code — each source identity is
    #                      preserved; the relationship needs review
    #   stale_code       : approved code no longer among the item's
    #                      current candidates — mapping needs re-review
    from collections import Counter
    code_use: Counter = Counter()
    for it in items_out:
        m = it.get("mapping")
        if m and m.get("status") in ("approved", "pending") \
                and m.get("catalogue_code"):
            code_use[m["catalogue_code"]] += 1
    for it in items_out:
        flags: list = []
        m = it.get("mapping")
        cands = it["match"]["candidates"]
        if it["match"]["status"] == "conflict":
            flags.append("match_conflict")
        elif len(cands) > 1:
            flags.append("multi_candidate")
        if m and m.get("status") in ("approved", "pending"):
            code = m.get("catalogue_code")
            if code and code_use.get(code, 0) > 1:
                flags.append("shared_code")
            if m.get("status") == "approved" and code and \
                    code not in {c["code"] for c in cands}:
                flags.append("stale_code")
        it["flags"] = flags

    coverage = crosswalk_coverage(items_out, stats["procedures"])

    is_cghs = getattr(catalogue, "scheme", "cghs") == "cghs"
    return {
        "production_enabled": is_cghs,
        "rate_source": "direct_master_ward_rates" if is_cghs else None,
        "rate_columns": list(RATE_COLUMNS),
        "ward": ward,
        "ward_rate_column": WARD_RATE_COLUMNS[ward],
        "ward_label": WARD_LABELS[ward],
        "stats": stats,
        "quantity_errors": quantity_errors,
        "coverage": coverage,
        "classification_stats": classify_stats(all_classifications),
        "items": items_out,
        "note": (("Direct CGHS ward master rates from the three Excel "
                  "workbooks (2,594 codes) — no multipliers; "
                  "non-numeric/unlisted master cells require manual review "
                  "and are never computed") if is_cghs else
                 "User-imported catalogue — production calculation disabled "
                 "until the base-rate structure is confirmed"),
    }


# ---------------------------------------------------------------------------
# Ward calculation (procedure-only; direct ward master rate, NO multipliers)
# ---------------------------------------------------------------------------

def calculate_procedure_rate(catalogue_record, *, ward: str, category: str,
                             qty=None, billed_amount=None,
                             approved_mapping: bool = False,
                             catalogue_record_for_reference=None,
                             candidates=None) -> dict:
    """Calculate a procedure amount from its ward's direct CGHS master rate.

    * ``category != "Procedure"`` → ``not_applicable`` (no rate assigned).
    * no approved mapping → ``mapping_required`` (no rate assigned).
    * approved code absent from the catalogue → ``rate_unavailable``.
    * ward's raw master cell is non-numeric (Unlisted / GST / malformed) →
      ``rate_review_required`` with the verbatim raw string preserved and
      NO computed value. Nothing is coerced or guessed.
    * plain-numeric ward master rate with an explicitly entered ``qty > 0``
      → ``calculated`` with the exact master rate (no multiplier), exact
      ``rate × qty`` amount and billed difference.
    * missing, zero, negative or non-numeric ``qty`` → ``quantity_invalid``
      with NO computed amount; no default, no half-day or other adjustment.
    """
    if ward not in WARD_RATE_COLUMNS:
        raise ValueError(f"unknown ward: {ward!r}")
    col = WARD_RATE_COLUMNS[ward]
    ref_rec = catalogue_record or catalogue_record_for_reference
    ref_rates = _rates_of(ref_rec) if ref_rec is not None else None
    if ref_rates is None and candidates:
        ref_rates = candidates[0].get("rates")

    out = {
        "status": "rate_review_required",
        "ward": ward,
        "ward_label": WARD_LABELS[ward],
        "ward_rate_column": col,
        "master_rate_raw": None,
        "master_rate_status": None,
        "master_rate": None,
        "ward_rate": None,
        "reference_rates": ref_rates,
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
        out["note"] = ("CGHS ward master rates apply only to identified "
                       "procedures — never to this row's category")
        return out
    if not approved_mapping:
        out["status"] = "mapping_required"
        out["reference_rates"] = None   # candidates' rates stay in match.candidates
        out["note"] = ("no approved catalogue mapping — no CGHS rate is "
                       "assigned to this item")
        return out
    if ref_rec is None or not hasattr(ref_rec, "ward_rate"):
        out["status"] = "rate_unavailable"
        out["reference_rates"] = None
        out["note"] = ("approved CGHS code is not present in the 2,594-record "
                       "master catalogue — no rate assigned")
        return out

    raw = ref_rec.ward_raw(ward)
    status = ref_rec.ward_status(ward)
    rate = ref_rec.ward_rate(ward)
    out["master_rate_raw"] = raw
    out["master_rate_status"] = status
    out["reference_rates"] = _rates_of(ref_rec)
    if rate is None:
        out["status"] = "rate_review_required"
        out["note"] = (f"{WARD_LABELS[ward]} master cell is {status} "
                       f"({raw!r}) — manual review required; no amount "
                       "computed and no silent coercion")
        return out

    out["master_rate"] = money_str(rate)
    out["ward_rate"] = money_str(rate)
    try:
        valid_quantity = parse_payable_qty(qty)
    except QuantityValidationError as exc:
        out["status"] = "quantity_invalid"
        out["calculated_amount"] = None
        out["difference"] = None
        out["note"] = str(exc)
        return out

    amount = quantize_paise(rate * valid_quantity)
    out["calculated_amount"] = money_str(amount)
    if billed_amount not in (None, ""):
        billed = parse_money(str(billed_amount))
        out["difference"] = money_str(
            Decimal(to_paise(billed)) / Decimal(100) - amount)
    out["status"] = "calculated"
    out["note"] = (f"direct {WARD_LABELS[ward]} CGHS master workbook rate "
                   f"({col}) × explicitly confirmed quantity")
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
            method = str(m.get("method") or "")
            if method in ("crosswalk_manual", "crosswalk_import"):
                # Phase 6 crosswalk approval: explicitly chosen from the
                # full catalogue by the user — re-validated structurally
                # (code exists, reason + approval history present), not
                # against similarity candidates.
                try:
                    catalogue.get(code)
                except KeyError:
                    raise ValueError(
                        f"{method}: unknown catalogue code {code}")
                if not str(m.get("reason") or m.get("note") or "").strip():
                    raise ValueError(
                        f"{method}: approved mapping {code} requires a "
                        "recorded reason")
                hist = m.get("history") or []
                if not any(isinstance(h, dict) and
                           h.get("action") in ("approve", "import")
                           for h in hist):
                    raise ValueError(
                        f"{method}: approved mapping {code} requires an "
                        "approval event in its history")
            elif code in {c["code"] for c in item["match"]["candidates"]}:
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
        elif m.get("status") == "pending":
            pcode = m.get("catalogue_code")
            if pcode:
                try:
                    catalogue.get(pcode)
                except KeyError:
                    raise ValueError(
                        f"pending mapping: unknown catalogue code {pcode}")
        out.append(dict(m))
    return out


# ===========================================================================
# Phase 6 — CGHS hospital-to-catalogue procedure crosswalk
# ===========================================================================

CROSSWALK_COLUMNS = [
    "hospital_description", "hospital_code", "department", "payer_group",
    "bill_reference", "catalogue_code", "reason",
]
CROSSWALK_METHODS = ("crosswalk_manual", "crosswalk_import")


def crosswalk_coverage(items: list, total_procedures: int) -> dict:
    """Coverage statistics over matched procedure items (never invents
    approvals — counts only what the data contains)."""
    approved = rejected = pending = unmapped = conflicting = 0
    for it in items:
        m = it.get("mapping")
        st = (m or {}).get("status")
        if st == "approved":
            approved += 1
        elif st == "rejected":
            rejected += 1
        elif st == "pending":
            pending += 1
        if not m and it["match"]["status"] == "unmatched":
            unmapped += 1
        if any(f in ("shared_code", "stale_code") for f in
               it.get("flags") or []):
            conflicting += 1
    return {
        "total_procedures": total_procedures,
        "approved": approved,
        "rejected": rejected,
        "pending_import": pending,
        "pending_review": total_procedures - approved - rejected,
        "unmapped": unmapped,
        "conflicting": conflicting,
    }


def search_catalogue(catalogue, query: str = "", speciality: str = None,
                     limit: int = 25) -> dict:
    """Deterministic catalogue search for the crosswalk workbench.

    Matches CGHS code (exact/prefix/substring), then description
    (prefix/substring/normalized), then speciality. Empty query browses
    in sr order. Never mutates anything; returns all three rate columns
    per record.
    """
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 25
    limit = max(1, min(limit, 100))
    q = (query or "").strip().casefold()
    nq = _norm(query or "")
    specialities = sorted({r.speciality for r in catalogue})
    scored = []
    for r in catalogue:
        if speciality and r.speciality != speciality:
            continue
        score = 9
        if q:
            code = r.code.casefold()
            desc = r.description.casefold()
            if code == q:
                score = 0
            elif code.startswith(q):
                score = 1
            elif q in code:
                score = 2
            elif desc.startswith(q):
                score = 3
            elif q in desc:
                score = 4
            elif nq and nq in _norm(r.description):
                score = 5
            elif q in (r.speciality or "").casefold():
                score = 6
            else:
                continue
        scored.append((score, r.sr, r))
    scored.sort(key=lambda t: (t[0], t[1]))
    return {
        "query": query or "",
        "speciality": speciality or "",
        "total": len(scored),
        "records": [_cand(r) for _, _, r in scored[:limit]],
        "specialities": specialities,
        "rate_columns": list(RATE_COLUMNS),
    }


def parse_crosswalk_csv(text: str) -> list:
    """Parse the documented crosswalk CSV template.

    Required columns: hospital_description, catalogue_code. Optional:
    hospital_code, department, payer_group, bill_reference, reason.
    Raises ValueError on empty/invalid files — never partially accepts a
    malformed header.
    """
    import csv
    import io
    if not isinstance(text, str) or not text.strip():
        raise ValueError("CSV text is empty")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV has no header row")
    fields = [str(f or "").strip() for f in reader.fieldnames]
    for req in ("hospital_description", "catalogue_code"):
        if req not in fields:
            raise ValueError(f"CSV missing required column: {req}")
    unknown = [f for f in fields if f and f not in CROSSWALK_COLUMNS]
    rows = []
    for i, raw in enumerate(reader, start=2):   # header is line 1
        rec = {}
        for k, v in (raw or {}).items():
            if k is None:
                continue
            rec[str(k).strip()] = str(v).strip() if v is not None else ""
        rows.append({
            "row_no": i,
            **{c: rec.get(c, "") for c in CROSSWALK_COLUMNS},
            "unknown_columns": unknown,
        })
    if not rows:
        raise ValueError("CSV contains no data rows")
    return rows


def _procedure_rows(extraction: dict) -> list:
    out = []
    for di, dept in enumerate(extraction.get("departments") or []):
        for ii, item in enumerate(dept.get("items") or []):
            cls = classify_item(item)
            if cls["category"] != "Procedure":
                continue
            out.append({
                "ref": {"dept_index": di, "item_index": ii,
                        "department": cls["department"],
                        "section": cls["payer_group"],
                        "sl_no": item.get("sl_no") or "",
                        "source_page": item.get("source_page")},
                "description": item.get("description_raw") or "",
                "normalized": _norm(item.get("description_raw") or ""),
                "hospital_code": str(item.get("service_code") or "").strip(),
                "department": cls["department"],
                "payer_group": cls["payer_group"],
            })
    return out


def build_import_preview(rows: list, extraction: dict, catalogue,
                         existing_mappings: list, source: str = "",
                         now: str = "") -> dict:
    """Validate crosswalk CSV rows — PREVIEW only, nothing is stored.

    Rules (Phase 6 §4/§5):
      * hospital item resolved by normalized description, disambiguated
        by hospital_code / department; unresolved or ambiguous rows are
        reported, never guessed;
      * catalogue codes validated against the real 2,594-record master store;
      * duplicate rows (same item, same code) are skipped;
      * conflicting rows (same item, different codes; existing approved
        or rejected mapping) are flagged — an approved crosswalk is
        never silently overwritten;
      * imported rows become status ``pending`` — an import never
        approves anything by itself;
      * multiple items sharing one CGHS code get a relationship-review
        warning while each source identity is preserved.
    """
    proc_rows = _procedure_rows(extraction)
    by_norm: dict = {}
    for p in proc_rows:
        by_norm.setdefault(p["normalized"], []).append(p)
    by_item_code: dict = {}
    for p in proc_rows:
        if p["hospital_code"]:
            by_item_code.setdefault(p["hospital_code"], []).append(p)

    existing_by_ref = {}
    for m in existing_mappings:
        if not isinstance(m, dict):
            continue
        ref = m.get("item_ref") or {}
        if ref.get("dept_index") is not None:
            existing_by_ref[(ref.get("dept_index"),
                             ref.get("item_index"))] = m

    seen_refs: dict = {}          # resolved ref -> (row_no, code)
    code_owners: dict = {}        # catalogue code -> [ref, ...] in batch
    preview_rows = []
    summary = {"total": 0, "ok": 0, "invalid": 0, "conflict": 0,
               "duplicate": 0, "will_create": 0, "will_update": 0,
               "will_skip": 0}

    for row in rows:
        summary["total"] += 1
        issues = []
        status, action = "ok", "will_create"
        resolved, record = None, None

        # --- resolve the hospital procedure row -------------------------
        desc = row.get("hospital_description", "")
        hcode = row.get("hospital_code", "")
        dept_filter = row.get("department", "")
        matches = list(by_norm.get(_norm(desc), []))
        if not matches and hcode:
            matches = [p for p in by_item_code.get(hcode, [])
                       if _norm(p["description"]) == _norm(desc) or not desc]
            if matches:
                issues.append("resolved by hospital code "
                              f"{hcode} (description not exact)")
        if dept_filter:
            filtered = [p for p in matches
                        if p["department"].casefold() ==
                        dept_filter.casefold()]
            if filtered:
                matches = filtered
            elif matches:
                issues.append(f"department filter '{dept_filter}' did not "
                              "match; ignored")
        if not matches:
            status, action = "invalid", "will_skip"
            issues.append("unknown hospital procedure — not found among "
                          "this claim's procedure rows; remains unmapped")
        elif len(matches) > 1:
            status, action = "conflict", "will_skip"
            issues.append(
                f"ambiguous hospital item ({len(matches)} rows share this "
                "description) — disambiguate with hospital_code/department")
        else:
            resolved = matches[0]

        # --- validate the catalogue code --------------------------------
        code = row.get("catalogue_code", "")
        if not code:
            status, action = "invalid", "will_skip"
            issues.append("catalogue_code is required")
        else:
            try:
                record = catalogue.get(code)
            except KeyError:
                status, action = "invalid", "will_skip"
                issues.append(f"invalid CGHS code '{code}' — not in the "
                              "2,594-record master catalogue")

        # --- duplicates / conflicts -------------------------------------
        if resolved is not None and record is not None:
            ref_key = (resolved["ref"]["dept_index"],
                       resolved["ref"]["item_index"])
            existing = existing_by_ref.get(ref_key)

            if ref_key in seen_refs:
                prev_row, prev_code = seen_refs[ref_key]
                if prev_code == record.code:
                    status, action = "duplicate", "will_skip"
                    issues.append(
                        f"duplicate of row {prev_row} (same item, same "
                        "code) — skipped")
                else:
                    status, action = "conflict", "will_skip"
                    issues.append(
                        f"conflicting duplicate: row {prev_row} maps this "
                        f"item to {prev_code}, this row to {record.code} "
                        "— both preserved for review, nothing applied")
            elif existing is not None:
                est = existing.get("status")
                ecode = existing.get("catalogue_code")
                if est == "approved":
                    status, action = "conflict", "will_skip"
                    issues.append(
                        f"item already has an APPROVED crosswalk "
                        f"({ecode}) — never overwritten by import; revise "
                        "explicitly in the workbench")
                elif est == "rejected":
                    status, action = "conflict", "will_skip"
                    issues.append(
                        "item has a REJECTED mapping — import cannot "
                        "reverse an explicit rejection; review required")
                elif est == "pending" and ecode == record.code:
                    status, action = "duplicate", "will_skip"
                    issues.append(
                        "identical pending mapping already exists — "
                        "skipped")
                elif est == "pending":
                    status, action = "ok", "will_update"
                    issues.append(
                        f"pending mapping {ecode} will be revised to "
                        f"{record.code} (still pending, never auto-"
                        "approved)")
            else:
                action = "will_create"

            # first row to claim this item wins — later rows for the same
            # item are compared against it (duplicate vs conflict)
            if ref_key not in seen_refs and \
                    action in ("will_create", "will_update"):
                seen_refs[ref_key] = (row.get("row_no"), record.code)

            # shared-code relationship review (warning only)
            if status in ("ok",):
                owners = code_owners.setdefault(record.code, [])
                if resolved["ref"] not in owners:
                    owners.append(resolved["ref"])
                if len(owners) > 1:
                    issues.append(
                        f"relationship review: {len(owners)} hospital "
                        f"items in this import map to {record.code} — "
                        "each source identity preserved; review before "
                        "approval")

        summary[status] = summary.get(status, 0) + 1
        if action in summary:
            summary[action] = summary.get(action, 0) + 1
        preview_rows.append({
            "row_no": row.get("row_no"),
            "hospital_description": desc,
            "hospital_code": hcode,
            "department": row.get("department", ""),
            "payer_group": row.get("payer_group", ""),
            "bill_reference": row.get("bill_reference", ""),
            "reason": row.get("reason", ""),
            "resolved": ({"ref": resolved["ref"],
                          "department": resolved["department"],
                          "payer_group": resolved["payer_group"],
                          "hospital_code": resolved["hospital_code"],
                          "description": resolved["description"]}
                         if resolved else None),
            "catalogue": ({"code": record.code,
                           "description": record.description,
                           "speciality": record.speciality,
                           "rates": _rates_of(record),
                           "rate_statuses": _rate_statuses_of(record),
                           "source_file": record.source_file,
                           "source_page": record.source_page,
                           "source_row": getattr(record, "source_row", None)}
                          if record else None),
            "status": status,
            "action": action,
            "issues": issues,
        })

    return {
        "source": source,
        "at": now,
        "rows": preview_rows,
        "summary": summary,
        "applied_would_be": summary["will_create"] + summary["will_update"],
    }


def apply_import_rows(preview: dict, mappings: list, *, source: str,
                      now: str, new_id=None) -> dict:
    """Apply a validated preview to the claim's mapping list.

    Only rows with action ``will_create`` / ``will_update`` are written,
    always as status ``pending`` (an import never approves). Every
    applied entry carries import provenance (source + date + CSV row)
    and a history event. Returns {"applied": n, "skipped": n}.
    """
    import uuid
    id_factory = new_id or (lambda: f"m-{uuid.uuid4().hex[:8]}")
    applied = skipped = 0
    for row in preview.get("rows", []):
        if row.get("action") not in ("will_create", "will_update"):
            skipped += 1
            continue
        resolved, record = row.get("resolved"), row.get("catalogue")
        if not resolved or not record:
            skipped += 1
            continue
        ref_key = (resolved["ref"]["dept_index"],
                   resolved["ref"]["item_index"])
        provenance = {"source": source, "at": now,
                      "csv_row": row.get("row_no")}
        event = {"action": "import", "at": now, "by": "user",
                 "source": source, "csv_row": row.get("row_no"),
                 "note": row.get("reason", "")}
        existing = next(
            (m for m in mappings if isinstance(m, dict)
             and (m.get("item_ref") or {}).get("dept_index") == ref_key[0]
             and (m.get("item_ref") or {}).get("item_index") == ref_key[1]),
            None)
        if existing is None:
            entry = {
                "mapping_id": id_factory(),
                "item_ref": dict(resolved["ref"]),
                "hospital_description": resolved["description"],
                "hospital_code": resolved.get("hospital_code", ""),
                "department": resolved.get("department", ""),
                "payer_group": resolved.get("payer_group", ""),
                "bill_reference": row.get("bill_reference", ""),
                "normalized_description": _norm(resolved["description"]),
                "catalogue_code": record["code"],
                "catalogue_description": record["description"],
                "catalogue_rates": dict(record["rates"]),
                "catalogue_speciality": record.get("speciality", ""),
                "method": "crosswalk_import",
                "evidence": {"via": "csv_import", **provenance},
                "reason": row.get("reason", ""),
                "note": row.get("reason", ""),
                "status": "pending",
                "approved_at": None,
                "decided_at": None,
                "approved_by": None,
                "version": 1,
                "candidates": [],
                "import": provenance,
                "history": [event],
            }
            mappings.append(entry)
            applied += 1
        else:
            existing["catalogue_code"] = record["code"]
            existing["catalogue_description"] = record["description"]
            existing["catalogue_rates"] = dict(record["rates"])
            existing["catalogue_speciality"] = record.get("speciality", "")
            existing["method"] = "crosswalk_import"
            existing["evidence"] = {"via": "csv_import", **provenance}
            existing["reason"] = row.get("reason", "") or \
                existing.get("reason", "")
            existing["note"] = existing.get("note", "")
            existing["status"] = "pending"
            existing["approved_at"] = None
            existing["decided_at"] = None
            existing["version"] = int(existing.get("version") or 1) + 1
            existing["import"] = provenance
            existing.setdefault("history", []).append(event)
            applied += 1
    return {"applied": applied, "skipped": skipped}


def export_mappings_csv(mappings: list, status_filter: str = "approved"
                        ) -> tuple:
    """Export mappings as CSV for backup/review. Default exports only
    APPROVED crosswalks (the production-relevant set). Returns
    (csv_text, row_count)."""
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "mapping_id", "hospital_description", "hospital_code",
        "department", "payer_group", "bill_reference",
        "catalogue_code", "catalogue_description",
        "rate_general", "rate_semi_private", "rate_private",
        "speciality", "method", "status", "version", "reason",
        "decided_at", "history_events",
    ])
    n = 0
    for m in mappings:
        if not isinstance(m, dict):
            continue
        if status_filter == "approved" and m.get("status") != "approved":
            continue
        rates = m.get("catalogue_rates") or {}
        ref = m.get("item_ref") or {}
        w.writerow([
            m.get("mapping_id", ""),
            m.get("hospital_description", ""),
            m.get("hospital_code", ""),
            m.get("department") or ref.get("department", ""),
            m.get("payer_group") or ref.get("section", ""),
            m.get("bill_reference", ""),
            m.get("catalogue_code") or "",
            m.get("catalogue_description") or "",
            rates.get("rate_general", ""),
            rates.get("rate_semi_private", ""),
            rates.get("rate_private", ""),
            m.get("catalogue_speciality", ""),
            m.get("method", ""),
            m.get("status", ""),
            m.get("version", ""),
            m.get("reason") or m.get("note") or "",
            m.get("decided_at") or m.get("approved_at") or "",
            len(m.get("history") or []),
        ])
        n += 1
    return buf.getvalue(), n
