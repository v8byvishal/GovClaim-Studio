"""Phase 8 — claim draft PDF generation (A4, printable).

Hard rules:

* No official CGHS or Railway claim template was ever supplied — every
  document this module produces is an APPLICATION DRAFT, marked
  ``DRAFT — PORTAL FORMAT NOT VERIFIED`` (CGHS) or
  ``DRAFT — RAILWAY FORMAT NOT VERIFIED`` (Railway) in the footer of
  every page, and it never claims an official submission format.
* Portal content is reproduced VERBATIM (original text and order); no
  portal field is invented. Parsed rows are shown only when an existing
  conservative parse produced them, and are labelled unverified.
* Money uses the established Decimal/paise policy (``money_str``);
  source discrepancies are displayed with their ORIGINAL differences and
  never silently corrected.
* Duplicate/composite handling follows Phase 4: nothing is merged at
  generation time; approved merges are shown as a linked presentation
  whose amount is counted ONCE and never added to annexure totals;
  composite ``+``/``++`` references stay on their single source row.
* Rates follow Phase 5/7: approved mappings are shown separately from
  candidates (a candidate rate is never presented as approved), ward
  multipliers are labels for identified procedures only, and no
  production calculation runs while the base-rate column is
  unconfirmed. Scheme isolation: a CGHS document never contains Railway
  data and a Railway document never contains CGHS data — not even as
  wording.
"""
from __future__ import annotations

import io
from datetime import datetime, timezone
from typing import Optional

from fpdf import FPDF
from fpdf.fonts import FontFace
from fpdf.enums import TextEmphasis, XPos, YPos

from .duplicates import analyze as dup_analyze, decompose_composites
from .money import money_str, parse_money, quantize_paise, to_paise
from .rates import WARD_MULTIPLIERS, match_extraction

__all__ = [
    "BANNERS", "prepare_analyses", "validate_finalize",
    "build_claim_pdf", "document_meta",
]

def _resolve_font_dir() -> str:
    """DejaVu fonts for the PDF renderer.

    Phase 10: fonts are bundled with the application (``data/fonts`` in
    the repository, ``<bundle>/data/fonts`` inside a frozen build) so the
    Windows portable EXE never depends on system fonts. The historical
    Linux system path remains as a last-resort fallback.
    """
    from .paths import resource_root
    bundled = resource_root() / "data" / "fonts"
    if (bundled / "DejaVuSans.ttf").is_file():
        return str(bundled)
    return "/usr/share/fonts/truetype/dejavu"


FONT_DIR = _resolve_font_dir()
FONT = "DJV"

BANNERS = {
    "cghs": "DRAFT \u2014 PORTAL FORMAT NOT VERIFIED",
    "railway": "DRAFT \u2014 RAILWAY FORMAT NOT VERIFIED",
}
SCHEME_LABEL = {"cghs": "CGHS", "railway": "RAILWAY"}

# Finance labels (FinancialSummary keys -> printed labels)
FIN_LABELS = [
    ("service_amount", "Hospital service amount"),
    ("total_discount", "Total discount"),
    ("amount_after_discount", "Amount after discount"),
    ("bill_of_supply", "Bill of supply"),
    ("tax_invoice", "Tax invoice"),
    ("total_payable", "Total payable"),
    ("authorization_amount", "Authorization amount"),
    ("authorization_payer_name", "Authorization payer"),
    ("deposit_cash", "Deposit \u2014 cash"),
    ("deposit_non_cash", "Deposit \u2014 non-cash"),
    ("deposit_total", "Deposit total"),
    ("to_pay_cash", "To Pay \u2014 cash"),
    ("to_pay_non_cash", "To Pay \u2014 non-cash"),
    ("to_pay_total", "To Pay total"),
    ("refunded", "Refunded / to be refunded"),
    ("net_payable", "Net payable"),
    ("amount_in_words", "Amount in words"),
]

PATIENT_LABELS = [
    ("patient_name", "Patient name"), ("uhid", "UHID"),
    ("ip_number", "IP number"), ("age_raw", "Age"),
    ("sex", "Sex"), ("doa_raw", "Date of admission"),
    ("dod_raw", "Date of discharge"), ("doctor", "Doctor"),
    ("speciality", "Speciality"), ("ward_name", "Ward"),
    ("bed_no", "Bed"), ("ward_bed", "Ward / bed"),
    ("relation_label", "Relation label"), ("relation_value", "Relation"),
    ("address", "Address"), ("bill_to", "Bill to"),
    ("reference_no", "Reference no."), ("gstin", "GSTIN"),
    ("billing_type", "Billing type"),
    ("authorization_no", "Authorization no."),
    ("tpa_corporate", "TPA / corporate"), ("employer_name", "Employer"),
]

BILL_LABELS = [
    ("bill_number", "Hospital bill number"),
    ("bill_date_raw", "Bill date"), ("bill_time_raw", "Bill time"),
    ("document_type", "Document type"), ("payer_code", "Payer code"),
    ("hospital_footer", "Hospital footer"),
]

TOTAL_LABELS = [
    ("printed_service_amount", "Printed service amount"),
    ("printed_payer_total", "Printed payer total"),
    ("printed_patient_total", "Printed patient total"),
    ("printed_grand_total", "Printed grand total"),
    ("payer_section_sum", "Computed payer-section sum"),
    ("patient_section_sum", "Computed patient-section sum"),
    ("sections_sum", "Computed sections sum (payer + patient)"),
    ("page1_department_sum", "Page-1 department sum"),
    ("item_count", "Item count"), ("department_count_page1",
                                   "Departments on page 1"),
    ("department_records", "Department records"),
]


# ---------------------------------------------------------------------------
# analyses + validation
# ---------------------------------------------------------------------------
def prepare_analyses(claim: dict, catalogue) -> dict:
    """Deterministic duplicate + rate analyses used by both the document
    and the finalization gate (computed once per request)."""
    ext = claim.get("extraction")
    scheme = claim.get("scheme") or "cghs"
    prepared = {"dup": None, "rate": None, "composites": None}
    if not ext or not isinstance(ext, dict):
        return prepared
    prepared["dup"] = dup_analyze(ext)
    prepared["composites"] = decompose_composites(ext)
    if scheme == "railway":
        if catalogue is None or len(catalogue) == 0:
            prepared["rate"] = {
                "scheme": "railway", "status": "pending_catalogue",
                "items": [], "stats": {},
                "production_enabled": False, "rate_columns": [],
                "note": ("Railway rate catalogue: pending_catalogue \u2014 "
                         "no rates are shown; no other scheme's rates are "
                         "ever substituted."),
            }
        else:
            prepared["rate"] = match_extraction(
                ext, catalogue,
                rate_mappings=claim.get("rate_mappings") or [],
                ward=claim.get("ward_category") or "semi")
    else:
        if catalogue is not None:
            prepared["rate"] = match_extraction(
                ext, catalogue,
                rate_mappings=claim.get("rate_mappings") or [],
                ward=claim.get("ward_category") or "semi")
    return prepared


def _active_decision(claim: dict, candidate_id: str) -> Optional[dict]:
    for d in claim.get("duplicate_decisions") or []:
        if d.get("candidate_id") != candidate_id:
            continue
        if d.get("decision") in ("approved", "rejected", "kept_separate") \
                and d.get("status") != "undone":
            return d
    return None


def validate_finalize(claim: dict, prepared: dict) -> dict:
    """Explicit finalization gate. Every blocking reason is returned so
    the UI can explain it to the user verbatim."""
    blocking, notices, warnings = [], [], []
    scheme = claim.get("scheme") or "cghs"
    ext = claim.get("extraction") or {}

    def block(code, message):
        blocking.append({"code": code, "message": message})

    # --- required source data -------------------------------------------
    if not ext.get("departments"):
        block("missing_extraction",
              "No hospital bill extraction is attached \u2014 source "
              "line items, department annexures and reconciliation "
              "cannot be verified.")
    patient_name = str((claim.get("patient") or {}).get("patient_name")
                       or "").strip()
    if not patient_name:
        block("missing_patient_name",
              "Required patient field missing: patient name is empty.")
    bill = claim.get("bill") or {}
    if not any(str(bill.get(k) or "").strip()
               for k in ("bill_number",)):
        ident = claim.get("patient") or {}
        if not any(str(ident.get(k) or "").strip()
                   for k in ("uhid", "ip_number")):
            block("missing_bill_identifier",
                  "Required identifier missing: provide the hospital "
                  "bill number, UHID or IP number.")

    # --- duplicate review -------------------------------------------------
    dup = prepared.get("dup") or {}
    pending_groups = [
        g for g in (dup.get("groups") or [])
        if _active_decision(claim, g.get("candidate_id")) is None]
    if pending_groups:
        block("unresolved_duplicate_candidates",
              f"{len(pending_groups)} duplicate candidate group(s) are "
              "still awaiting manual review (approve / reject / keep "
              "separate) \u2014 nothing is merged automatically.")

    # --- scheme-specific rate review -------------------------------------
    rate = prepared.get("rate") or {}
    if rate.get("status") == "pending_catalogue":
        block("railway_catalogue_pending",
              "Railway rate catalogue is pending import \u2014 procedure "
              "rate review cannot be completed. No rates are fabricated "
              "and no other scheme's catalogue is used.")
    else:
        pending_proc = [
            it for it in (rate.get("items") or [])
            if (it.get("classification") or {}).get("category")
            == "Procedure"
            and (it.get("mapping") or {}).get("status") != "approved"]
        if pending_proc:
            block("pending_rate_review",
                  f"{len(pending_proc)} procedure item(s) have no "
                  "approved manual rate mapping \u2014 approve mappings "
                  "before finalizing (candidates are never auto-"
                  "approved).")

    # --- source extraction errors ----------------------------------------
    errors = [w for w in (ext.get("warnings") or [])
              if w.get("severity") == "error"]
    if errors:
        block("extraction_errors",
              f"{len(errors)} extraction error(s) must be reviewed: "
              + "; ".join(f"{w.get('code')}: {w.get('message')}"
                          for w in errors[:3]))

    # --- non-blocking notices (always explicit) ---------------------------
    notices.append({
        "code": "official_template_not_verified",
        "message": "No official claim PDF template was ever supplied \u2014 "
                   "this document is an application draft, not a verified "
                   "government submission form."})
    if scheme == "cghs":
        paste = claim.get("portal_paste") or {}
        if paste.get("raw_text"):
            notices.append({
                "code": "portal_format_not_verified",
                "message": "Portal paste is preserved verbatim; only the "
                           "conservative line parse exists \u2014 the "
                           "official CGHS portal layout is NOT verified "
                           "(no portal sample was supplied)."})
        else:
            notices.append({
                "code": "portal_paste_absent",
                "message": "No CGHS portal paste is attached to this "
                           "claim."})
    else:
        paste = claim.get("portal_paste") or {}
        if paste.get("raw_text"):
            notices.append({
                "code": "portal_awaiting_sample",
                "message": "Railway portal sample not supplied \u2014 raw "
                           "capture only (parse_status=awaiting_sample); "
                           "no portal layout is invented."})
        else:
            notices.append({
                "code": "portal_absent",
                "message": "No Railway portal information was supplied "
                           "\u2014 section omitted, nothing invented."})
    notices.append({
        "code": "production_rates_disabled",
        "message": "Semi-Private base-rate column is unconfirmed \u2014 "
                   "no production rate calculation appears in this "
                   "document."})

    # --- non-blocking warnings (original differences preserved) -----------
    for w in (ext.get("warnings") or []):
        if w.get("severity") in ("warning", "error"):
            warnings.append({
                "code": w.get("code") or "extraction_warning",
                "message": f"{w.get('message')} (page {w.get('page')})"
                if w.get("page") else str(w.get("message"))})
    seen_disc = set()
    disc_sources = [
        (claim.get("finance") or {}).get("discrepancies") or [],
        ((ext.get("finance") or {}).get("normalized") or {})
        .get("discrepancies") or [],
    ]
    for disc_list in disc_sources:
        for d in disc_list:
            key = (d.get("field"), d.get("printed_a"), d.get("printed_b"))
            if key in seen_disc:
                continue
            seen_disc.add(key)
            warnings.append({
                "code": "finance_discrepancy",
                "message": f"{d.get('field')}: {d.get('printed_a')} vs "
                           f"{d.get('printed_b')} \u2014 {d.get('detail')} "
                           "(kept as printed, not corrected)"})
    for d in claim.get("source_conflicts") or []:
        warnings.append({
            "code": "source_conflict",
            "message": f"{d.get('key')}: hospital={d.get('hospital_value')} "
                       f"portal={d.get('portal_value')} \u2014 both "
                       "sources retained for review"})

    return {"blocking": blocking, "notices": notices, "warnings": warnings}


def document_meta(claim: dict, mode: str) -> dict:
    scheme = claim.get("scheme") or "cghs"
    claim_id = claim.get("claim_id") or "unknown"
    return {
        "filename": f"{scheme}_{claim_id}_claim_draft.pdf",
        "banner": BANNERS[scheme],
        "scheme": scheme,
        "mode": mode,
        "claim_id": claim_id,
    }


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------
def _s(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    return str(v)


class _Doc(FPDF):
    def __init__(self, claim: dict, mode: str, generated_at: str,
                 total_pages: Optional[int],
                 margins: Optional[dict] = None):
        super().__init__(format="A4", unit="mm")
        self.claim = claim
        self.mode = mode
        self.generated_at = generated_at
        self.total_pages = total_pages
        # Phase 9.5 letterhead settings: the TOP margin is the reserved
        # letterhead area — it stays blank on EVERY page (fpdf resets the
        # cursor to the top margin on add_page). Defaults reproduce the
        # Phase 1–9 layout exactly (14/18/14/14).
        from .settings import DEFAULT_LETTERHEAD
        cfg = dict(DEFAULT_LETTERHEAD)
        if margins:
            cfg.update({k: v for k, v in margins.items()
                        if k in DEFAULT_LETTERHEAD})
        self.page_margins = cfg
        self.set_margins(cfg["left"], cfg["top"], cfg["right"])
        self.set_auto_page_break(True, margin=cfg["bottom"])
        for style, fname in (("", "DejaVuSans.ttf"),
                             ("B", "DejaVuSans-Bold.ttf")):
            self.add_font(FONT, style, f"{FONT_DIR}/{fname}")
        self.add_font("DJVM", "", f"{FONT_DIR}/DejaVuSansMono.ttf")
        self.set_font(FONT, "", 8.5)

    # -- page furniture ----------------------------------------------------
    def footer(self):
        # The footer lives INSIDE the bottom margin, never above the
        # printable area, and spans exactly the printable width.
        bottom = float(self.page_margins.get("bottom", 18))
        footer_off = min(14.0, max(8.0, bottom - 4.0))
        self.set_y(-footer_off)
        self.set_draw_color(180, 180, 190)
        left = float(self.page_margins.get("left", 14))
        right = float(self.page_margins.get("right", 14))
        self.line(left, self.get_y(), 210 - right, self.get_y())
        self.ln(1.5)
        if self.mode == "final_railway":
            banner = "FINAL \u2014 INTERNAL RAILWAY CONSOLIDATED BILL"
        elif self.mode == "standard_bill":
            banner = ("STANDARD GOVERNMENT HOSPITAL BILL \u2014 INTERNAL "
                      "(NOT AN OFFICIAL SUBMISSION)")
        elif self.mode == "test_print":
            banner = "LETTERHEAD TEST PRINT \u2014 NOT A CLAIM DOCUMENT"
        else:
            banner = BANNERS.get(self.claim.get("scheme") or "cghs",
                                 BANNERS["cghs"])
        self.set_font(FONT, "B", 6.6)
        self.set_text_color(160, 60, 40)
        self.cell(95, 4, banner, align="L")
        self.set_font(FONT, "", 6.6)
        self.set_text_color(90, 90, 100)
        self.cell(45, 4, f"Claim {self.claim.get('claim_id')}",
                  align="C")
        total = f" / {self.total_pages}" if self.total_pages else ""
        self.cell(42, 4, f"Page {self.page_no()}{total}", align="R")
        self.set_text_color(0, 0, 0)

    # -- building blocks ---------------------------------------------------
    def h1(self, text: str):
        self.set_font(FONT, "B", 15)
        self.set_text_color(28, 32, 48)
        self.cell(0, 8, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_text_color(0, 0, 0)

    def banner_box(self, text: str):
        self.set_fill_color(255, 244, 224)
        self.set_draw_color(214, 168, 74)
        self.set_font(FONT, "B", 9)
        self.set_text_color(120, 78, 0)
        self.multi_cell(0, 6, text, border=1, fill=True, align="C",
                        new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_text_color(0, 0, 0)
        self.set_fill_color(255, 255, 255)
        self.ln(2)

    def _content_bottom(self) -> float:
        """Bottom of the printable area (page height minus the
        configured bottom margin)."""
        return 297.0 - float(self.page_margins.get("bottom", 18))

    def section(self, text: str):
        if self.get_y() > self._content_bottom() - 34:
            self.add_page()
        self.set_fill_color(44, 52, 74)
        self.set_text_color(255, 255, 255)
        self.set_font(FONT, "B", 9.5)
        self.cell(0, 7, f"  {text}", border=1, fill=True,
                  new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_text_color(0, 0, 0)
        self.set_fill_color(255, 255, 255)
        self.ln(1.5)

    def sub(self, text: str):
        if self.get_y() > self._content_bottom() - 21:
            self.add_page()
        self.set_font(FONT, "B", 8.2)
        self.set_text_color(60, 66, 90)
        self.cell(0, 5, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_text_color(0, 0, 0)

    def note(self, text: str, mono: bool = False, size: float = 7.4):
        if self.get_y() > self._content_bottom() - 13:
            self.add_page()
        self.set_font("DJVM" if mono else FONT, "", size)
        self.set_text_color(80, 80, 90)
        self.multi_cell(0, 4, text, new_x=XPos.LMARGIN,
                        new_y=YPos.NEXT)
        self.set_text_color(0, 0, 0)

    def kv_grid(self, pairs, cols=2):
        """pairs: list of (label, value). With cols=2 each row holds two
        label/value pairs side by side; with cols=1 one pair per row."""
        pairs = [(_s(k), _s(v)) for k, v in pairs]
        if not pairs:
            self.note("\u2014")
            return
        widths = [42, 49, 42, 49] if cols == 2 else [45, 137]
        rows = (len(pairs) + cols - 1) // cols
        self.set_fill_color(255, 255, 255)
        self.set_text_color(0, 0, 0)
        with self.table(col_widths=widths,
                        first_row_as_headings=False,
                        text_align=("LEFT",) * len(widths),
                        padding=(1.2, 1.5, 1.2, 1.5)) as t:
            for r in range(rows):
                row = t.row()
                for c in range(cols):
                    i = r * cols + c
                    lab, val = pairs[i] if i < len(pairs) else ("", "")
                    row.cell(lab)
                    row.cell(val if val else "\u2014")

    def data_table(self, headers, rows, widths, aligns=None,
                   font_size=7.0, row_line_height=3.6):
        if not rows:
            self.note("  (none)")
            return
        aligns = aligns or ("LEFT",) * len(headers)
        s = font_size / 7.0
        self.set_fill_color(255, 255, 255)
        self.set_text_color(0, 0, 0)
        with self.table(
            col_widths=widths,
            text_align=aligns,
            v_align="TOP",
            line_height=row_line_height,
            padding=(0.9, 1.1, 0.9, 1.1),
            headings_style=FontFace(
                emphasis=TextEmphasis.B, size_pt=font_size,
                color=(0, 0, 0), fill_color=(232, 234, 242)),
        ) as t:
            hr = t.row()
            for h in headers:
                hr.cell(h)
            for r in rows:
                row = t.row()
                for v in r:
                    row.cell(_s(v) if v not in (None, "") else "\u2014")


# -- section builders -------------------------------------------------------
def _title_block(pdf: _Doc, claim: dict, mode: str):
    scheme = SCHEME_LABEL.get(claim.get("scheme") or "cghs", "CGHS")
    pdf.h1(f"{scheme} CLAIM \u2014 {'FINALIZE CHECK' if mode == 'finalize' else 'DRAFT'} DOCUMENT")
    pdf.set_font(FONT, "", 8)
    pdf.set_text_color(90, 90, 100)
    pdf.cell(0, 4,
             f"Application draft generated by GovClaim Studio \u00b7 "
             f"not an official government form \u00b7 "
             f"generated {pdf.generated_at}",
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(0, 0, 0)
    pdf.ln(1)
    pdf.banner_box(BANNERS[claim.get("scheme") or "cghs"]
                   + "  \u00b7  NOT AN OFFICIAL SUBMISSION FORM")
    meta = [
        ("Claim ID", claim.get("claim_id")),
        ("Scheme", scheme),
        ("Claim status", claim.get("status")),
        ("Ward category", claim.get("ward_category")),
        ("Document mode", "Finalize-check draft" if mode == "finalize"
         else "Preview draft"),
        ("Claim updated", claim.get("updated_at")),
        ("Hospital PDF file",
         ((claim.get("extraction") or {}).get("source") or {})
         .get("filename") or "\u2014"),
    ]
    pdf.kv_grid(meta, cols=2)
    pdf.ln(2)


def _patient_bill_sections(pdf: _Doc, claim: dict):
    pdf.section("1. Patient & admission details (hospital bill source)")
    patient = claim.get("patient") or {}
    if not isinstance(patient, dict):
        patient = {}
    ev = patient.get("evidence") or {}
    if not isinstance(ev, dict):        # legacy str-coerced evidence
        ev = {}
    pairs = []
    for key, label in PATIENT_LABELS:
        val = patient.get(key)
        if val in (None, "") and key not in ("patient_name",):
            continue
        page = (ev.get(key) or {}).get("page") if isinstance(ev.get(key),
                                                             dict) else None
        pairs.append((label, f"{val}" + (f"  (p.{page})" if page else "")
                      if val not in (None, "") else "\u2014"))
    pdf.kv_grid(pairs, cols=2)

    pdf.section("2. Hospital bill information (source)")
    bill = claim.get("bill") or {}
    if not isinstance(bill, dict):
        bill = {}
    bev = bill.get("evidence") or {}
    if not isinstance(bev, dict):       # legacy str-coerced evidence
        bev = {}
    pairs = []
    for key, label in BILL_LABELS:
        val = bill.get(key)
        if val in (None, ""):
            continue
        page = (bev.get(key) or {}).get("page") if isinstance(bev.get(key),
                                                              dict) else None
        pairs.append((label, f"{val}" + (f"  (p.{page})" if page else "")))
    ext_src = (claim.get("extraction") or {}).get("source") or {}
    if ext_src:
        pairs.append(("Extraction file", ext_src.get("filename")))
        pairs.append(("Source SHA-256",
                      (ext_src.get("sha256") or "")[:32] + "\u2026"
                      if ext_src.get("sha256") else "\u2014"))
        pairs.append(("Source pages", ext_src.get("pages")))
    if not pairs:
        pairs = [("\u2014", "No bill information saved")]
    pdf.kv_grid(pairs, cols=2)


def _finance_sections(pdf: _Doc, claim: dict, ext: dict):
    pdf.section("3. Financial summary (source values \u2014 not corrected)")
    pdf.sub("3a. Reviewed financial summary (as saved on the claim)")
    finance = claim.get("finance") or {}
    pairs = []
    for key, label in FIN_LABELS:
        val = finance.get(key)
        if val in (None, ""):
            continue
        pairs.append((label, val))
    if not pairs:
        pairs = [("Values", "none saved")]
    pdf.kv_grid(pairs, cols=2)

    # verbatim printed amounts from the extraction (label -> raw text)
    fields = (ext.get("finance") or {}).get("fields") or {}
    if fields:
        pdf.sub("3b. Printed amounts verbatim from the hospital bill "
                "(original labels and text)")
        rows = []
        for label, f in fields.items():
            raw = (f or {}).get("raw") or (f or {}).get("value") or ""
            page = (f or {}).get("page")
            rows.append([label, raw, f"p.{page}" if page else ""])
        pdf.data_table(["Printed label", "Printed value (verbatim)",
                        "Source"], rows, [70, 88, 24],
                       ("LEFT", "LEFT", "CENTER"))

    pdf.sub("3c. Printed totals extracted from the bill")
    totals = ext.get("totals") or {}
    rows = []
    for key, label in TOTAL_LABELS:
        if key in totals and totals[key] not in (None, ""):
            rows.append([label, totals[key]])
    if rows:
        pdf.data_table(["Total", "Value (as printed / computed)"],
                       rows, [110, 72], ("LEFT", "RIGHT"))
    else:
        pdf.note("No printed totals extracted.")


def _reconciliation_section(pdf: _Doc, claim: dict, ext: dict,
                            prepared: dict):
    pdf.section("4. Reconciliation summary (differences shown, "
                "never silently corrected)")
    departments = ext.get("departments") or []
    if not departments:
        pdf.note("No extraction attached \u2014 reconciliation unavailable.")
        return

    # per-department computed totals, sections kept apart
    rows = []
    dept_order = []
    for d in departments:
        name = d.get("name") or "(unnamed)"
        if name not in dept_order:
            dept_order.append(name)
    for name in dept_order:
        entries = [d for d in departments if (d.get("name") or
                                              "(unnamed)") == name]
        payer = patient = 0
        paise_p = paise_pt = 0
        items_n = 0
        printed = []
        for d in entries:
            if d.get("printed_dept_total"):
                printed.append(str(d["printed_dept_total"]))
            for it in d.get("items") or []:
                items_n += 1
                amt = it.get("amount")
                if amt in (None, ""):
                    continue
                p = to_paise(parse_money(str(amt)))
                if (it.get("section") or "payer") == "payer":
                    paise_p += p
                else:
                    paise_pt += p
        payer = money_str(paise_p / 100)
        patient = money_str(paise_pt / 100)
        rows.append([name, str(items_n), payer, patient,
                     " + ".join(printed) if printed else "\u2014"])
    pdf.data_table(
        ["Department", "Items", "Computed payer subtotal",
         "Computed patient-payable subtotal", "Printed dept total(s)"],
        rows, [50, 14, 38, 40, 40],
        ("LEFT", "CENTER", "RIGHT", "RIGHT", "RIGHT"), font_size=6.6)
    pdf.note("Payer and patient-payable sections are distinct printed "
             "groups of the same bill \u2014 they are listed separately "
             "here and never added into each other, so no service is "
             "counted twice.")

    totals = ext.get("totals") or {}
    pdf.sub("4a. Printed vs computed (original differences preserved)")
    cmp_rows = []
    pairs_cmp = [
        ("printed_payer_total", "payer_section_sum", "Payer section"),
        ("printed_patient_total", "patient_section_sum",
         "Patient-payable section"),
        ("printed_grand_total", "sections_sum", "Grand total"),
        ("printed_service_amount", "sections_sum",
         "Service amount vs sections sum"),
    ]
    for pk, ck, label in pairs_cmp:
        pv, cv = totals.get(pk), totals.get(ck)
        if pv in (None, "") or cv in (None, ""):
            continue
        try:
            diff = quantize_paise(parse_money(str(cv))) - \
                quantize_paise(parse_money(str(pv)))
            diff_s = money_str(diff)
            flag = "MATCH" if diff == 0 else f"DIFFERENCE {diff_s}"
        except Exception:
            diff_s, flag = "\u2014", "unparsed"
        cmp_rows.append([label, pv, cv, flag])
    if cmp_rows:
        pdf.data_table(["Comparison", "Printed", "Computed",
                        "Difference (computed \u2212 printed)"],
                       cmp_rows, [54, 40, 40, 48],
                       ("LEFT", "RIGHT", "RIGHT", "RIGHT"))
    else:
        pdf.note("No printed/computed pairs available for comparison.")

    warnings = (prepared.get("validation") or {}).get("warnings") or []
    if warnings:
        pdf.sub("4b. Warnings with original differences")
        pdf.data_table(["Type", "Warning (as raised, not corrected)"],
                       [[w.get("code"), w.get("message")]
                        for w in warnings],
                       [46, 136], ("LEFT", "LEFT"))


def _portal_section(pdf: _Doc, claim: dict):
    scheme = claim.get("scheme") or "cghs"
    pdf.section("5. Portal claim paste \u2014 ORIGINAL TEXT "
                "(format not verified)")
    paste = claim.get("portal_paste")
    if not paste or not (paste.get("raw_text") or "").strip():
        if scheme == "railway":
            pdf.note("No Railway portal information was supplied \u2014 "
                     "section omitted; nothing is invented.")
        else:
            pdf.note("No CGHS portal paste is attached to this claim.")
        return
    meta = [
        ("Parse status", paste.get("parse_status")),
        ("Mapping status", paste.get("mapping_status")),
        ("Pasted at", paste.get("pasted_at")),
        ("Parsed rows", paste.get("row_count")),
        ("Unparsed lines", paste.get("unparsed_lines")),
    ]
    pdf.kv_grid(meta, cols=2)
    pdf.ln(1)

    rows = paste.get("rows") or []
    if rows:
        pdf.sub("Parsed rows \u2014 conservative line parse only, NOT a "
                "verified portal layout")
        pdf.data_table(
            ["Code", "Description", "Qty", "Rate", "Amount"],
            [[r.get("code"), r.get("description"), r.get("qty"),
              r.get("rate"), r.get("amount")] for r in rows],
            [24, 88, 18, 24, 28],
            ("LEFT", "LEFT", "CENTER", "RIGHT", "RIGHT"))
    else:
        pdf.note("No parsed rows \u2014 no portal layout is invented for "
                 "this paste.")

    corrections = paste.get("corrections") or []
    if corrections:
        pdf.sub("Reviewed portal corrections (recorded separately from "
                "the original paste)")
        pdf.data_table(
            ["Field", "Original", "Corrected value", "At"],
            [[c.get("field"), c.get("original"), c.get("value"),
              c.get("at")] for c in corrections],
            [50, 44, 50, 38], ("LEFT", "LEFT", "LEFT", "LEFT"))

    conflicts = claim.get("source_conflicts") or []
    if conflicts:
        pdf.sub("Source conflicts (both values retained)")
        pdf.data_table(
            ["Key", "Hospital value", "Portal value", "Status"],
            [[c.get("key"), c.get("hospital_value"), c.get("portal_value"),
              c.get("status")] for c in conflicts],
            [46, 54, 54, 28], ("LEFT", "LEFT", "LEFT", "CENTER"))

    pdf.sub("ORIGINAL PASTED TEXT \u2014 preserved verbatim (text and "
            "order unmodified)")
    pdf.set_font("DJVM", "", 6.8)
    pdf.set_text_color(40, 40, 45)
    for line in (paste.get("raw_text") or "").split("\n"):
        text = line if line.strip() else " "
        # multi_cell wraps long lines without altering character order
        if pdf.get_y() > 266:
            pdf.add_page()
        pdf.multi_cell(0, 3.5, text, new_x=XPos.LMARGIN,
                       new_y=YPos.NEXT)
    pdf.set_text_color(0, 0, 0)
    pdf.set_font(FONT, "", 8.5)
    pdf.ln(1)
    pdf.note("Unrecognized portal content is never dropped: everything "
             "pasted appears above exactly as provided.")


def _duplicates_section(pdf: _Doc, claim: dict, prepared: dict):
    pdf.section("6. Duplicate & composite review (Phase 4 decisions \u2014 "
                "nothing merged at generation)")
    decisions = claim.get("duplicate_decisions") or []
    dup = prepared.get("dup") or {}

    if decisions:
        pdf.sub("Recorded decisions")
        rows = []
        for d in decisions:
            merged = d.get("merged") or {}
            rows.append([
                d.get("candidate_id"),
                (d.get("identity") or {}).get("name")
                or merged.get("base_name") or "",
                d.get("decision"),
                d.get("status"),
                merged.get("amount_total") if d.get("decision") == "approved"
                and d.get("status") != "undone" else "",
                (d.get("note") or "")[:60],
            ])
        pdf.data_table(
            ["Candidate", "Identity / base name", "Decision", "Status",
             "Merged amount (once)", "Note"],
            rows, [30, 46, 24, 20, 32, 30],
            ("LEFT", "LEFT", "CENTER", "CENTER", "RIGHT", "LEFT"),
            font_size=6.6)
        # approved merges as linked presentations (amount counted once)
        for d in decisions:
            if d.get("decision") != "approved" or d.get("status") == "undone":
                continue
            m = d.get("merged") or {}
            src = m.get("source_rows") or d.get("original_rows") or []
            refs = ", ".join(
                f"Sl {r.get('sl_no')} (p.{r.get('source_page')})"
                for r in src if isinstance(r, dict)) or "\u2014"
            pdf.note(
                f"MERGED PRESENTATION (approved \u00b7 counted ONCE \u00b7 "
                f"original rows retained in the annexure): "
                f"{m.get('base_name') or ''} \u00b7 qty {m.get('qty_total')} "
                f"\u00b7 amount {m.get('amount_total')} \u00b7 source rows: "
                f"{refs}. This amount is NOT added to any annexure subtotal.",
                size=7.0)
    else:
        pdf.note("No duplicate decisions recorded on this claim.")

    # pending candidates stay visible
    pending = []
    for g in (dup.get("groups") or []):
        if _active_decision(claim, g.get("candidate_id")) is None:
            pending.append(g)
    if pending:
        pdf.sub("PENDING \u2014 awaiting manual review (never auto-"
                "approved, never auto-merged)")
        pdf.data_table(
            ["Candidate", "Department", "Rows", "Confidence",
             "Base name"],
            [[g.get("candidate_id"), g.get("department"),
              g.get("row_count"), g.get("confidence"),
              g.get("base_name")] for g in pending],
            [32, 46, 16, 26, 62],
            ("LEFT", "LEFT", "CENTER", "CENTER", "LEFT"))

    composites = prepared.get("composites") or []
    if composites:
        pdf.sub("Composite references (single source rows \u2014 quantity "
                "and amount shown once, never split)")
        rows = []
        for c in composites[:40]:
            rows.append([
                (c.get("kind") or "").replace("_", " "),
                c.get("department") or "",
                c.get("original_description") or "",
                f"qty {c.get('qty')} \u00b7 amount {c.get('amount')} "
                "(single row)",
                f"Sl {c.get('sl_no')} (p.{c.get('source_page')})",
                "No" if c.get("financial_split") is False else "?",
            ])
        pdf.data_table(
            ["Kind", "Department", "Original row description (verbatim)",
             "Qty / amount (once)", "Source row",
             "Financial split"],
            rows, [24, 30, 62, 26, 24, 16],
            ("LEFT", "LEFT", "LEFT", "RIGHT", "LEFT", "CENTER"),
            font_size=6.4)
        if len(composites) > 40:
            pdf.note(f"\u2026 {len(composites) - 40} further composite "
                     "reference row(s) exist in the annexures \u2014 each "
                     "keeps its single original amount.")
    else:
        pdf.note("No composite (multi-reference) rows detected.")


def _rates_section(pdf: _Doc, claim: dict, prepared: dict):
    scheme = claim.get("scheme") or "cghs"
    pdf.section("7. Rates & ward rules (procedure-only, "
                "production calculation disabled)")
    ward = claim.get("ward_category") or "semi"
    ward_rows = [
        ["General", str(WARD_MULTIPLIERS["general"]),
         "label only \u2014 no calculation"],
        ["Semi-Private", str(WARD_MULTIPLIERS["semi"]),
         "label only \u2014 no calculation"],
        ["Private", str(WARD_MULTIPLIERS["private"]),
         "label only \u2014 no calculation"],
    ]
    pdf.data_table(["Ward category", "Multiplier", "Applied in this "
                    "document"],
                   ward_rows, [50, 40, 92],
                   ("LEFT", "CENTER", "LEFT"))
    pdf.note(f"Selected ward category for this claim: {ward}. "
             "Multipliers apply to identified procedures only \u2014 never "
             "to medicines, injections, pharmacy, consumables, "
             "investigations, consultations or room rent. Production "
             "rate calculation: DISABLED (base-rate column "
             "unconfirmed) \u2014 no computed rate appears anywhere in "
             "this document. No New Empanelment, Fresh Empanelment or "
             "\u00b15% rule is applied.")

    rate = prepared.get("rate") or {}
    if rate.get("status") == "pending_catalogue":
        pdf.sub("Railway rate catalogue status")
        pdf.note(rate.get("note") or
                 "Railway rate catalogue pending \u2014 no rates shown.")
        return

    pdf.sub("APPROVED MAPPINGS (human decisions only)")
    mappings = [m for m in (claim.get("rate_mappings") or [])
                if m.get("status") == "approved"]
    if mappings:
        rows = []
        for m in mappings:
            rates = m.get("catalogue_rates") or {}
            rate_txt = " / ".join(f"{k}: {v}" for k, v in rates.items()) \
                or "\u2014"
            rows.append([
                m.get("hospital_description") or "",
                m.get("catalogue_code") or "",
                m.get("catalogue_description") or "",
                rate_txt,
                m.get("method") or "",
                m.get("version") or 1,
            ])
        pdf.data_table(
            ["Hospital item", "Code", "Catalogue description",
             "Catalogue rate columns (original)", "Method", "Ver"],
            rows, [44, 20, 44, 44, 20, 10],
            ("LEFT", "LEFT", "LEFT", "LEFT", "LEFT", "CENTER"),
            font_size=6.4)
    else:
        pdf.note("No approved rate mappings on this claim.")

    pdf.sub("CANDIDATE RATES \u2014 NOT APPROVED (shown for review only; "
            "never presented as approved)")
    cand_rows = []
    for it in (rate.get("items") or []):
        mapping = it.get("mapping") or {}
        if mapping.get("status") == "approved":
            continue
        cands = (it.get("match") or {}).get("candidates") or []
        if not cands:
            continue
        hosp = (it.get("hospital") or {}).get("item_name") or \
            (it.get("hospital") or {}).get("description_raw") or ""
        for c in cands:
            cr = c.get("rates") or {}
            cand_rows.append([
                hosp, c.get("code") or "",
                " / ".join(f"{k}: {v}" for k, v in cr.items()),
                "CANDIDATE \u2014 NOT APPROVED",
                (it.get("match") or {}).get("method") or "",
            ])
    if cand_rows:
        pdf.data_table(
            ["Hospital item", "Candidate code",
             "Candidate rate columns", "Status", "Match tier"],
            cand_rows, [46, 22, 52, 44, 18],
            ("LEFT", "LEFT", "LEFT", "CENTER", "LEFT"), font_size=6.4)
    else:
        pdf.note("No pending candidates (every procedure either has an "
                 "approved mapping or no catalogue candidate).")


def _limitations_section(pdf: _Doc, claim: dict, validation: dict):
    pdf.section("8. Document limitations & verification status")
    rows = [[n.get("code"), n.get("message")]
            for n in validation.get("notices") or []]
    pdf.data_table(["Notice", "Explanation"], rows, [56, 126],
                   ("LEFT", "LEFT"), font_size=6.8)
    # scheme-aware wording: a Railway document never names CGHS and a
    # CGHS document never names Railway (scheme isolation, §15)
    label = SCHEME_LABEL.get(claim.get("scheme") or "cghs", "CGHS")
    pdf.note(f"This document is a GovClaim Studio application draft. It "
             f"does not represent an official {label} claim form, and no "
             "official submission format has been verified.")


def _annexures(pdf: _Doc, claim: dict, ext: dict, prepared: dict):
    departments = ext.get("departments") or []
    if not departments:
        pdf.add_page()
        pdf.section("Annexures \u2014 department-wise line items")
        pdf.note("No extraction attached \u2014 no annexures to render.")
        return

    # group by department name, first-seen order, rows kept in order
    order, groups = [], {}
    for idx, d in enumerate(departments):
        name = d.get("name") or "(unnamed department)"
        if name not in groups:
            groups[name] = []
            order.append(name)
        for item in d.get("items") or []:
            row = dict(item)
            row["_entry_index"] = idx
            groups[name].append(row)

    # approved merges per department (linked presentation)
    merges_by_dept = {}
    for dec in claim.get("duplicate_decisions") or []:
        if dec.get("decision") == "approved" and \
                dec.get("status") != "undone" and dec.get("merged"):
            m = dec["merged"]
            merges_by_dept.setdefault(m.get("department") or "",
                                      []).append((dec, m))

    for n, name in enumerate(order, start=1):
        pdf.add_page()
        suffix = ""
        entries = [d for d in departments
                   if (d.get("name") or "(unnamed department)") == name]
        if len(entries) > 1:
            suffix = f"  ({len(entries)} source sections)"
        pdf.section(f"Annexure {n} \u2014 {name}{suffix}")

        rows = groups[name]
        # subtotals per section (payer vs patient-payable kept apart)
        p_paise = pt_paise = 0
        for it in rows:
            amt = it.get("amount")
            if amt in (None, ""):
                continue
            p = to_paise(parse_money(str(amt)))
            if (it.get("section") or "payer") == "payer":
                p_paise += p
            else:
                pt_paise += p
        printed_totals = [str(d.get("printed_dept_total"))
                          for d in entries
                          if d.get("printed_dept_total")]
        computed_p = [str(d.get("computed_total")) for d in entries
                      if d.get("computed_total") not in (None, "")]
        printed_txt = ", ".join(printed_totals) if printed_totals \
            else "\u2014"
        extra = f" \u00b7 computed total(s): {', '.join(computed_p)}" \
            if computed_p else ""
        pdf.note(
            f"Rows: {len(rows)} \u00b7 computed payer subtotal: "
            f"{money_str(p_paise / 100)} \u00b7 computed patient-payable "
            f"subtotal: {money_str(pt_paise / 100)} \u00b7 printed "
            f"department total(s): {printed_txt}{extra}", size=7.0)

        table_rows = []
        for i, it in enumerate(rows, start=1):
            desc = it.get("description_raw") or it.get("item_name") or ""
            refs_parts = []
            if it.get("service_code"):
                refs_parts.append(str(it["service_code"]))
            if it.get("hsn"):
                refs_parts.append(f"HSN:{it['hsn']}")
            if it.get("pmis_reference"):
                refs_parts.append(f"PMIS:{it['pmis_reference']}")
            for a in (it.get("alias_parts") or []):
                refs_parts.append(str(a))
            composite = ("+" in str(it.get("service_code") or "")
                         or "+" in desc or "++" in desc)
            if composite:
                refs_parts.append("COMPOSITE (amount shown once)")
            sl = it.get("sl_no") or str(i)
            section = it.get("section") or "payer"
            group = "Patient" if section == "patient_payable" else "Payer"
            page = it.get("source_page")
            table_rows.append([
                sl, desc, "\n".join(refs_parts),
                it.get("qty_raw") or it.get("qty") or "",
                it.get("unit") or "\u2014",
                it.get("unit_rate_raw") or it.get("unit_rate") or "",
                it.get("amount_raw") or it.get("amount") or "",
                group, f"p.{page}" if page else "\u2014",
            ])
        pdf.data_table(
            ["Sl", "Item description (verbatim, multiline preserved)",
             "Code / HSN / PMIS references", "Qty", "Unit", "Rate",
             "Amount", "Payer group", "Source"],
            table_rows,
            [8, 56, 34, 12, 12, 16, 16, 14, 14],
            ("CENTER", "LEFT", "LEFT", "RIGHT", "CENTER", "RIGHT",
             "RIGHT", "CENTER", "CENTER"),
            font_size=6.2, row_line_height=3.4)

        merges = merges_by_dept.get(name) or []
        if merges:
            pdf.sub("Approved merged presentations for this department "
                    "(linked \u00b7 counted ONCE \u00b7 not added to the "
                    "subtotals above)")
            mrows = []
            for dec, m in merges:
                src = m.get("source_rows") or dec.get("original_rows") or []
                refs = ", ".join(
                    f"Sl {r.get('sl_no')} (p.{r.get('source_page')})"
                    for r in src if isinstance(r, dict))
                mrows.append([
                    dec.get("candidate_id"), m.get("base_name"),
                    m.get("qty_total"), m.get("amount_total"), refs,
                ])
            pdf.data_table(
                ["Candidate", "Merged name", "Qty total",
                 "Amount (once)", "Linked original rows"],
                mrows, [30, 56, 20, 26, 50],
                ("LEFT", "LEFT", "RIGHT", "RIGHT", "LEFT"),
                font_size=6.6)
            pdf.note("Original rows remain in the table above exactly as "
                     "printed; the merged presentation replaces them for "
                     "claim reading only and is never added on top.")


# -- top-level --------------------------------------------------------------
def _render(claim: dict, prepared: dict, mode: str, generated_at: str,
            total_pages: Optional[int],
            margins: Optional[dict] = None) -> _Doc:
    pdf = _Doc(claim, mode, generated_at, total_pages, margins=margins)
    pdf.add_page()
    ext = claim.get("extraction") or {}
    _title_block(pdf, claim, mode)
    _patient_bill_sections(pdf, claim)
    _finance_sections(pdf, claim, ext)
    _reconciliation_section(pdf, claim, ext, prepared)
    _portal_section(pdf, claim)
    _duplicates_section(pdf, claim, prepared)
    _rates_section(pdf, claim, prepared)
    _limitations_section(pdf, claim,
                         prepared.get("validation") or
                         {"notices": []})
    _annexures(pdf, claim, ext, prepared)
    return pdf


def build_claim_pdf(claim: dict, prepared: dict, *,
                    mode: str = "preview",
                    generated_at: Optional[str] = None,
                    margins: Optional[dict] = None
                    ) -> tuple[bytes, int]:
    """Render the A4 draft PDF. Two passes so every footer can print
    'Page X of Y' with the true total. ``margins`` carries the saved
    Letterhead & Print settings (Phase 9.5) — the top margin is blank
    on every page."""
    if generated_at is None:
        generated_at = datetime.now(timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC")
    # validation is computed once and reused by both passes (warnings are
    # shown on previews too; blocking reasons apply to finalize)
    prepared.setdefault("validation", validate_finalize(claim, prepared))
    first = _render(claim, prepared, mode, generated_at, None,
                    margins=margins)
    total = first.page
    second = _render(claim, prepared, mode, generated_at, total,
                     margins=margins)
    data = second.output()  # bytearray -> bytes-like
    return bytes(data), total


# ---------------------------------------------------------------------------
# Phase 9.5 — internal final Railway consolidated bill + letterhead test page
# ---------------------------------------------------------------------------
FINAL_RAILWAY_LABEL = "FINAL \u2014 INTERNAL RAILWAY CONSOLIDATED BILL"
FINAL_RAILWAY_DISCLAIMER = (
    "Internal consolidation built from the hospital PDF source "
    "(extraction + approved corrections + approved merges + approved "
    "custom/local codes). NOT an official Railway submission format.")


def _render_final_railway(claim: dict, consolidated: dict,
                          validation: dict, generated_at: str,
                          total_pages: Optional[int],
                          margins: Optional[dict]) -> _Doc:
    pdf = _Doc(claim, "final_railway", generated_at, total_pages,
               margins=margins)
    pdf.add_page()
    pdf.h1(FINAL_RAILWAY_LABEL)
    pdf.set_font(FONT, "", 8)
    pdf.set_text_color(90, 90, 100)
    pdf.cell(0, 4, f"Generated {generated_at} \u00b7 GovClaim Studio \u00b7 "
                   "internal document \u2014 no portal paste is used",
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(0, 0, 0)
    pdf.ln(1)
    pdf.banner_box(FINAL_RAILWAY_LABEL + "  \u00b7  " +
                   FINAL_RAILWAY_DISCLAIMER)
    meta = [
        ("Claim ID", claim.get("claim_id")),
        ("Scheme", "RAILWAY"),
        ("Claim status", claim.get("status")),
        ("Hospital PDF file",
         ((claim.get("extraction") or {}).get("source") or {})
         .get("filename") or "\u2014"),
        ("Consolidated at", consolidated.get("generated_at")),
        ("Document mode", "Internal consolidated bill"),
    ]
    pdf.kv_grid(meta, cols=2)
    pdf.ln(2)

    _patient_bill_sections(pdf, claim)

    # --- dept-wise consolidated items -----------------------------------
    for dept in consolidated.get("departments") or []:
        pdf.section(f"Annexure \u2014 {dept.get('department')}")
        for grp in dept.get("payer_groups") or []:
            pdf.sub(f"{grp.get('payer_group') or 'payer'} \u2014 "
                    f"{len(grp.get('rows') or [])} consolidated row(s)")
            rows = grp.get("rows") or []
            if not rows:
                continue
            with pdf.table(col_widths=[12, 24, 66, 14, 14, 30, 34],
                           text_align=("CENTER", "LEFT", "LEFT", "RIGHT",
                                       "LEFT", "RIGHT", "RIGHT"),
                           padding=(1.0, 1.4, 1.0, 1.4)) as t:
                head = t.row()
                for h in ("SL", "Code", "Description", "Qty", "Unit",
                          "Rate", "Amount"):
                    head.cell(h)
                for i, r in enumerate(rows, start=1):
                    row = t.row()
                    if r.get("kind") == "merged":
                        sl = f"M{i}"
                        code = "\u2014"
                        desc = (str(r.get("item_name") or "")
                                + f" \u00b7 consolidated {r.get('row_count')} "
                                  "source rows")
                        srcs = ", ".join(
                            str(x.get("sl_no") or "?")
                            for x in (r.get("source_rows") or []))
                        desc += f" (source rows {srcs})"
                    elif r.get("kind") == "manual":
                        sl = f"A{i}"
                        code = str(r.get("service_code") or "")
                        desc = (str(r.get("item_name") or "")
                                + " \u00b7 manual code (approved)")
                    else:
                        sl = str(r.get("sl_no") or i)
                        code = str(r.get("service_code") or "")
                        desc = str(r.get("item_name") or "")
                        if r.get("corrected_fields"):
                            desc += " \u00b7 corrected (original retained)"
                        page = r.get("source_page")
                        if page:
                            desc += f" \u00b7 source p.{page}"
                    row.cell(sl)
                    row.cell(code)
                    row.cell(desc)
                    row.cell(_s(r.get("qty")))
                    row.cell(_s(r.get("unit")))
                    row.cell(_s(r.get("rate")))
                    row.cell(_s(r.get("amount")))
            pdf.ln(1.5)

    # --- financial summary ----------------------------------------------
    totals = consolidated.get("totals") or {}
    pdf.section("Financial summary (consolidated)")
    pdf.kv_grid([
        ("Source total (hospital PDF)", totals.get("source_total")),
        ("Voided rows total", totals.get("voided_total")),
        ("Corrected source total", totals.get("corrected_source_total")),
        ("Consolidated lines", totals.get("lines_total")),
        ("Approved merges", totals.get("merged_total")),
        ("Approved manual items", totals.get("manual_total")),
        ("CONSOLIDATED TOTAL", totals.get("consolidated_total")),
        ("Document", FINAL_RAILWAY_LABEL),
    ], cols=2)
    pdf.ln(2)

    # --- reconciliation warnings ----------------------------------------
    pdf.section("Reconciliation warnings")
    warns = consolidated.get("warnings") or []
    if warns:
        for w in warns:
            pdf.note(f"\u25a0 {w.get('code')}: {w.get('message')}")
    else:
        pdf.note("No reconciliation warnings.")

    # --- adjustment history ---------------------------------------------
    pdf.section("Adjustment history (originals preserved)")
    history = consolidated.get("adjustment_history") or []
    if not history:
        pdf.note("No corrections, voids, merges or manual items recorded.")
    for h in history:
        kind = h.get("type")
        if kind == "merge":
            pdf.note(
                f"\u25b8 merge {h.get('candidate_id')} \u00b7 "
                f"dept {h.get('department')} \u00b7 qty "
                f"{h.get('qty_total')} \u00b7 amount "
                f"{h.get('amount_total')} \u00b7 original rates retained "
                "per source row")
        elif kind == "correction":
            parts = []
            for field, ch in (h.get("changes") or {}).items():
                parts.append(f"{field}: {ch.get('original')!r} \u2192 "
                             f"{ch.get('new')!r}")
            pdf.note(f"\u25b8 correction row sl={h.get('sl_no')} \u00b7 "
                     + "; ".join(parts)
                     + f" \u00b7 reason: {h.get('reason')}"
                     if h.get("reason") else
                     "\u25b8 correction " + "; ".join(parts))
        elif kind == "void":
            pdf.note(f"\u25b8 void sl={h.get('sl_no')} "
                     f"{h.get('item_name')} \u00b7 amount "
                     f"{h.get('original_amount')} \u00b7 reason: "
                     f"{h.get('reason')} \u00b7 by {h.get('user')}")
        elif kind == "manual_item":
            pdf.note(f"\u25b8 manual item {h.get('code')} "
                     f"{h.get('description')} \u00b7 amount "
                     f"{h.get('amount')} \u00b7 reason: {h.get('reason')}")

    # --- notices (incl. blocking reasons) --------------------------------
    pdf.section("Validation notices")
    for n in (validation.get("notices") or []):
        pdf.note(f"\u25b8 {n.get('code')}: {n.get('message')}")
    for w in (validation.get("warnings") or []):
        pdf.note(f"\u25b0 {w.get('code')}: {w.get('message')}")
    for b in (validation.get("blocking") or []):
        pdf.note(f"\u2716 BLOCKING {b.get('code')}: {b.get('message')}")
    return pdf


def build_final_railway_pdf(claim: dict, consolidated: dict,
                            validation: dict, *,
                            margins: Optional[dict] = None,
                            generated_at: Optional[str] = None
                            ) -> tuple[bytes, int]:
    """Render the internal final Railway consolidated bill (two passes
    for a true 'Page X of Y')."""
    if generated_at is None:
        generated_at = datetime.now(timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC")
    first = _render_final_railway(claim, consolidated, validation,
                                  generated_at, None, margins)
    total = first.page
    second = _render_final_railway(claim, consolidated, validation,
                                   generated_at, total, margins)
    return bytes(second.output()), total


def build_letterhead_test_pdf(margins: Optional[dict] = None,
                              generated_at: Optional[str] = None
                              ) -> tuple[bytes, int]:
    """Test Print Preview page: content only inside the printable area;
    the reserved letterhead area (top margin) stays completely blank."""
    if generated_at is None:
        generated_at = datetime.now(timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC")
    claim = {"scheme": "cghs", "claim_id": "letterhead-test"}
    pdf = _Doc(claim, "test_print", generated_at, None, margins=margins)
    pdf.add_page()
    pdf.h1("Letterhead print test")
    cfg = pdf.page_margins
    pdf.note(f"Generated {generated_at} \u00b7 configured margins (mm): "
             f"top {cfg['top']} \u00b7 bottom {cfg['bottom']} \u00b7 "
             f"left {cfg['left']} \u00b7 right {cfg['right']}")
    pdf.note("The area ABOVE this point (the top margin) is the reserved "
             "letterhead area and is intentionally left blank on every "
             "page \u2014 your pre-printed letterhead shows through.")
    pdf.ln(2)
    pdf.section("Printable content area")
    for i in range(1, 6):
        pdf.note(f"Sample printable line {i} \u2014 text stays inside the "
                 "configured printable area on every page.")
    pdf.ln(2)
    pdf.kv_grid([("Test", "Letterhead test print"),
                 ("Page", f"{pdf.page_no()}"),
                 ("Reserved area", "blank (top margin)"),
                 ("Banner", "footer, inside bottom margin")], cols=2)
    data = pdf.output()
    return bytes(data), pdf.page


# ---------------------------------------------------------------------------
# Phase 9.6 — Standard Government Hospital Bill (Sections A–E)
# ---------------------------------------------------------------------------
STANDARD_BILL_TITLE = "STANDARD GOVERNMENT HOSPITAL BILL"


def _render_standard_bill(bill: dict, generated_at: str,
                          total_pages: Optional[int],
                          margins: Optional[dict]) -> "_Doc":
    claim = {"scheme": bill.get("scheme") or "cghs",
             "claim_id": bill.get("claim_id") or ""}
    pdf = _Doc(claim, "standard_bill", generated_at, total_pages,
               margins=margins)
    pdf.add_page()

    # -- title + honesty banner ------------------------------------------
    pdf.h1(STANDARD_BILL_TITLE)
    pdf.set_font(FONT, "", 8)
    pdf.set_text_color(90, 90, 100)
    pdf.cell(0, 4,
             f"Standardized internal copy of the hospital bill \u00b7 "
             f"generated {generated_at} \u00b7 claim "
             f"{bill.get('claim_id', '')}",
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(0, 0, 0)
    pdf.ln(1)
    pdf.banner_box(bill.get("notice") or
                   "Internal standardized bill \u2014 not an official "
                   "submission template.")

    # -- Section A --------------------------------------------------------
    pdf.section("Section A \u2014 Patient and Admission Details")
    rows = []
    for r in bill.get("section_a") or []:
        if r.get("corrected"):
            status = "corrected"
        elif not r.get("value"):
            status = "missing \u2014 blank"
        elif r.get("review"):
            status = "review"
        else:
            status = "extracted"
        rows.append([r.get("label"), r.get("value") or "\u2014",
                     r.get("page") or "\u2014", status])
    pdf.data_table(
        ["Primary field", "Value", "Page", "Status"],
        rows, widths=[54, 73, 14, 41],
        aligns=("LEFT", "LEFT", "CENTER", "LEFT"))
    pdf.note("Only the eleven primary fields are shown. Address, phone, "
             "attendant and relative details are intentionally excluded. "
             "Missing values stay blank \u2014 never fabricated.")

    # -- Section B --------------------------------------------------------
    b = bill.get("section_b") or {}
    pdf.section("Section B \u2014 Hospital and Bill Information")
    pdf.kv_grid([
        ("Hospital name", b.get("hospital_name")),
        ("Original bill number", b.get("original_bill_number")),
        ("Bill date", b.get("bill_date")),
        ("Source file", b.get("source_file")),
        ("Source pages", b.get("source_pages")),
        ("Bill date note", b.get("bill_date_note")),
    ], cols=2)
    pdf.note("Hospital name, original bill number and Bill Date are kept "
             "separate; Bill Date is never taken from the discharge date.")
    pdf.ln(1)

    # -- Section C --------------------------------------------------------
    pdf.section("Section C \u2014 Department-Wise Bill Breakup")
    depts = bill.get("section_c") or []
    if not depts:
        pdf.note("No department line items in this claim.")
    for group in depts:
        name = group.get("department") or "Unassigned"
        items = group.get("items") or []
        pdf.sub(f"{name}  ({len(items)} item{'s' if len(items) != 1 else ''})")
        if not items:
            pdf.note("  (no line items captured for this department)")
            continue
        rows = []
        for it in items:
            rows.append([
                it.get("sl_no") or "",
                (it.get("service_code") or "") + (
                    (" / " + it.get("hsn")) if it.get("hsn") else ""),
                it.get("description_raw") or it.get("item_name") or "",
                it.get("qty_raw") or it.get("qty") or "",
                it.get("unit_rate_raw") or it.get("unit_rate") or "",
                it.get("amount") if it.get("amount") is not None
                else it.get("amount_raw") or "",
                "payer" if it.get("section") == "payer" else "patient",
                it.get("source_page") or "\u2014",
            ])
        pdf.data_table(
            ["Sl", "Code / HSN", "Description (original)", "Qty",
             "Rate", "Amount", "Group", "Pg"],
            rows,
            widths=[8, 24, 58, 12, 24, 24, 18, 14],
            aligns=("CENTER", "LEFT", "LEFT", "RIGHT", "RIGHT",
                    "RIGHT", "CENTER", "CENTER"),
            font_size=6.8, row_line_height=3.4)
        pdf.ln(1)

    # -- Section D --------------------------------------------------------
    d = bill.get("section_d") or {}
    pdf.section("Section D \u2014 Financial Summary")
    printed = d.get("printed") or {}
    pdf.kv_grid([
        ("Original service amount", printed.get("service_amount")),
        ("Department total (printed)", printed.get("department_total_printed")),
        ("Deposit Cash", printed.get("deposit_cash")),
        ("Deposit NonCash", printed.get("deposit_non_cash")),
        ("Deposit Total", printed.get("deposit_total")),
        ("To Pay Cash", printed.get("to_pay_cash")),
        ("To Pay NonCash", printed.get("to_pay_non_cash")),
        ("To Pay Total", printed.get("to_pay_total")),
        ("Patient Payable", d.get("patient_payable")),
        ("Payer Payable", d.get("payer_payable")),
        ("Net Payable", printed.get("net_payable")),
        ("Grand total (printed)", printed.get("printed_grand_total")),
    ], cols=2)
    pdf.ln(1)
    if d.get("department_totals"):
        pdf.sub("Department totals (paise-exact sums of printed line items)")
        pdf.data_table(
            ["Department", "Computed total"],
            [[t.get("department"), t.get("computed_total") or "\u2014"]
             for t in d.get("department_totals")],
            widths=[120, 62], aligns=("LEFT", "RIGHT"))
        clt = d.get("computed_lines_total") or "\u2014"
        pdf.note(f"Computed lines total: {clt}")
    disc = d.get("discrepancies") or []
    if disc:
        pdf.sub("Reconciliation discrepancies (recorded, never adjusted)")
        for x in disc:
            comp = x.get("computed") or "\u2013"
            prnt = x.get("printed") or "\u2013"
            diff = (f" \u00b7 difference {x.get('difference')}"
                    if x.get("difference") else "")
            pdf.note(f"\u25a0 {x.get('code')}: computed {comp} vs printed "
                     f"{prnt}{diff} \u00b7 {x.get('detail', '')}")
    else:
        pdf.note("No reconciliation discrepancies recorded.")
    if d.get("amount_in_words"):
        pdf.note(f"Amount in words (printed): {d['amount_in_words']}")
    pdf.note(d.get("note") or "")

    # -- Section E --------------------------------------------------------
    pdf.section("Section E \u2014 Manual Corrections (audit history)")
    entries = bill.get("section_e") or []
    if not entries:
        pdf.note("No manual corrections recorded.")
    else:
        rows = []
        for e in entries:
            rows.append([
                e.get("kind", ""),
                e.get("field", ""),
                e.get("original") or "\u2014",
                e.get("corrected") or "\u2014",
                e.get("reason") or "\u2014",
                e.get("user") or "",
                e.get("at") or "",
                "reversed" if e.get("reversed") else "active",
            ])
        pdf.data_table(
            ["Kind", "Field / row", "Original (preserved)", "Corrected",
             "Reason", "By", "When", "State"],
            rows,
            widths=[16, 26, 40, 34, 26, 14, 18, 8],
            font_size=6.4, row_line_height=3.2)
        pdf.note("Original extracted values are never overwritten; "
                 "corrections remain reversible where recorded.")

    # -- notices ----------------------------------------------------------
    warns = bill.get("warnings") or []
    if warns:
        pdf.section("Notices")
        for w in warns:
            pdf.note(f"\u25a0 {w.get('code')}: {w.get('message')}")
    return pdf


def build_standard_bill_pdf(bill: dict, *,
                            margins: Optional[dict] = None,
                            generated_at: Optional[str] = None
                            ) -> tuple:
    """Render the Standard Government Bill (two passes for Page X of Y)."""
    if generated_at is None:
        generated_at = datetime.now(timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC")
    first = _render_standard_bill(bill, generated_at, None, margins)
    total = first.page
    second = _render_standard_bill(bill, generated_at, total, margins)
    return bytes(second.output()), total
