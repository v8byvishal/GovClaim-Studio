"""Local HTTP server for GovClaim Studio (localhost only).

Binds 127.0.0.1 by default — a single-computer application that must not
be exposed on the hospital network. Saved claims are encrypted at rest
(AES-256-GCM, see app.crypto); uploaded PDFs are extracted in memory and
never written to disk.

Serves the Phase 1 UI (a working copy of the audited starter) and a small
JSON API used by the interface:

    GET  /api/health                service status
    GET  /api/catalogue/cghs        CGHS catalogue metadata (1998 records)
    GET  /api/catalogue/railway     Railway catalogue status (pending)
    GET  /api/claims?scheme=X       list saved claims for a scheme
    POST /api/claims                save a claim draft (scheme-separated)
    POST /api/extract               Phase 2: extract an uploaded hospital PDF

No authentication, no cloud, no external services — a local desktop
workflow. Run:  python -m app.server
"""
from __future__ import annotations

import errno
import json
import os
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .catalogue import (CGHSRateCatalogue, RAILWAY_CATALOGUE_JSON,
                        RailwayRateCatalogue, RateCatalogueError)
from .models import (
    ClaimDocument,
    FinancialSummary,
    HospitalBillInfo,
    PatientAdmissionDetails,
    PortalClaimPaste,
    new_claim,
)
from .money import parse_money
from .storage import ClaimCipherError, ClaimStore

STATIC_DIR = Path(__file__).resolve().parent / "static"
# Local-only binding by design: this is a single-computer application and must
# never be exposed on the hospital network. No environment variable can widen
# the bind address (the port stays configurable for lab use).
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("GOVCLAIM_PORT", "8765"))

_FINANCE_KEYS = (
    "service_amount", "total_discount", "amount_after_discount", "bill_of_supply",
    "tax_invoice", "total_payable", "authorization_amount", "deposit_cash",
    "deposit_non_cash", "deposit_total", "to_pay_cash", "to_pay_non_cash",
    "to_pay_total", "refunded", "net_payable",
)

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class AppContext:
    """Shared state for the server process."""

    def __init__(self, railway_catalogue_path=None):
        self.store = ClaimStore()
        self.cghs_catalogue = CGHSRateCatalogue.load()
        # Phase 7: the Railway store loads the user's own imported file
        # when one exists (env override for isolated tests); otherwise it
        # stays honestly pending — CGHS data is never substituted.
        path = (railway_catalogue_path
                or os.environ.get("GOVCLAIM_RAILWAY_CATALOGUE_PATH")
                or str(RAILWAY_CATALOGUE_JSON))
        self.railway_catalogue = RailwayRateCatalogue.load_installed(
            Path(path))


def _money_or_none(value):
    if value is None or value == "" or value == "—":
        return None
    if isinstance(value, (int, float)):
        raise InvalidOperation(f"money must be a printed string, got {value!r}")
    return parse_money(str(value))


def build_claim(payload: dict, catalogue=None) -> ClaimDocument:
    """Build a scheme-correct claim document from a UI payload.

    Raises ValueError on unknown scheme, bad money, or a scheme/class
    mismatch. Money strings are parsed strictly — malformed values are
    rejected, never guessed.
    """
    scheme = payload.get("scheme")
    if scheme not in ("cghs", "railway"):
        raise ValueError(f"unknown scheme: {scheme!r}")
    claim = new_claim(scheme)

    title = payload.get("title") or ""
    ward = payload.get("ward_category") or "semi"
    if ward not in ("general", "semi", "private"):
        raise ValueError(f"unknown ward category: {ward!r}")
    claim.title = str(title)
    claim.ward_category = ward

    patient = payload.get("patient") or {}
    if not isinstance(patient, dict):
        raise ValueError("patient must be an object")
    allowed_patient = set(PatientAdmissionDetails.__dataclass_fields__)
    # scalars are string-coerced; structured evidence travels as-is
    # (a re-save of a loaded claim must not turn evidence dicts into
    # their str() representation)
    claim.patient = PatientAdmissionDetails(
        **{k: (v if isinstance(v, (dict, list)) else str(v))
           for k, v in patient.items() if k in allowed_patient}
    )

    bill = payload.get("bill") or {}
    if not isinstance(bill, dict):
        raise ValueError("bill must be an object")
    allowed_bill = set(HospitalBillInfo.__dataclass_fields__)
    claim.bill = HospitalBillInfo(
        **{k: (int(v) if k == "page_count" and v else v)
           for k, v in bill.items() if k in allowed_bill}
    )

    finance = payload.get("finance") or {}
    if not isinstance(finance, dict):
        raise ValueError("finance must be an object")
    fin_kwargs = {}
    for key in _FINANCE_KEYS:
        if key in finance:
            fin_kwargs[key] = _money_or_none(finance[key])
    for key in ("authorization_payer_name", "amount_in_words", "refunded_label"):
        if key in finance and finance[key] is not None:
            fin_kwargs[key] = str(finance[key])
    claim.finance = FinancialSummary(**fin_kwargs)

    raw_portal = payload.get("portal_raw")
    # Phase 9.5 Section D: the Railway workflow has NO portal-paste
    # step. Any portal_raw sent for a Railway claim is ignored — the
    # CGHS parser is never invoked for Railway, no PortalClaimPaste is
    # created, and draft review never requires portal text. CGHS keeps
    # its exact byte-exact capture + conservative parse (unchanged).
    if raw_portal and scheme == "cghs":
        if not isinstance(raw_portal, str):
            raise ValueError("portal_raw must be a string")
        # Exact raw retention — never trimmed or rewritten. The parse is
        # performed server-side with the same conservative parser the
        # preview endpoint uses (Phase 3).
        from .portal import apply_portal_corrections, parse_portal
        parsed = parse_portal(raw_portal)
        portal_corrections = payload.get("portal_corrections")
        if portal_corrections is not None:
            if not isinstance(portal_corrections, list):
                raise ValueError("portal_corrections must be a list")
            parsed = apply_portal_corrections(
                parsed,
                [c for c in portal_corrections if isinstance(c, dict)])
        claim.portal_paste = PortalClaimPaste(
            scheme=scheme, raw_text=raw_portal, **parsed
        )

    extraction = payload.get("extraction")
    if extraction is not None:
        if not isinstance(extraction, dict):
            raise ValueError("extraction must be an object")
        claim.extraction = extraction
    corrections = payload.get("corrections")
    if corrections is not None:
        if not isinstance(corrections, list):
            raise ValueError("corrections must be a list")
        claim.corrections = [c for c in corrections if isinstance(c, dict)]

    # CGHS-first bill sheet: the editable rows ("Load Into Bill" from the
    # portal parse + manual rows) travel with the draft. Plain dicts,
    # stored byte-faithful — rates inside are source evidence or explicit
    # user edits; resolution against approved sources happens at compute
    # time (/api/bill/compute), never silently at save time. Omitting the
    # key on a save never wipes stored rows (Phase-7 omit rule).
    bill_rows = payload.get("bill_rows")
    if bill_rows is not None:
        if not isinstance(bill_rows, list):
            raise ValueError("bill_rows must be a list")
        claim.bill_rows = [dict(r) for r in bill_rows
                           if isinstance(r, dict)]

    # Phase 4: duplicate review decisions + merge audit travel with the
    # draft. Approved+active merges are re-validated against THIS
    # extraction (rules are deterministic) — a save that would violate an
    # identity safeguard fails loudly instead of silently dropping or
    # re-applying a merge. History/timestamps pass through untouched.
    duplicate_decisions = payload.get("duplicate_decisions")
    if duplicate_decisions is not None:
        if not isinstance(duplicate_decisions, list):
            raise ValueError("duplicate_decisions must be a list")
        from .duplicates import validate_decisions
        claim.duplicate_decisions = validate_decisions(
            claim.extraction, duplicate_decisions)

    # Phase 5: manual catalogue mappings travel with the draft and are
    # re-validated against a fresh deterministic match (CGHS only — the
    # Railway store never receives CGHS mappings or rates).
    rate_mappings = payload.get("rate_mappings")
    if rate_mappings is not None:
        if not isinstance(rate_mappings, list):
            raise ValueError("rate_mappings must be a list")
        if rate_mappings:
            from .rates import validate_rate_mappings
            if scheme == "cghs":
                from .catalogue import CGHSRateCatalogue
                cat = catalogue or CGHSRateCatalogue.load()
            else:
                # Phase 7: Railway decisions validate against the RAILWAY
                # catalogue only — CGHS codes can never validate here, and
                # with no imported catalogue the mappings cannot exist.
                if catalogue is None or len(catalogue) == 0:
                    raise ValueError(
                        "rate mappings require the imported Railway "
                        "catalogue (pending_catalogue) — CGHS rates are "
                        "never used for Railway")
                cat = catalogue
            claim.rate_mappings = validate_rate_mappings(
                claim.extraction, cat, rate_mappings)
        else:
            claim.rate_mappings = []

    # Phase 6: crosswalk import audit log travels with the draft (batch
    # provenance only — entries themselves carry per-row provenance).
    crosswalk_imports = payload.get("crosswalk_imports")
    if crosswalk_imports is not None:
        if not isinstance(crosswalk_imports, list):
            raise ValueError("crosswalk_imports must be a list")
        if crosswalk_imports and scheme != "cghs":
            raise ValueError("crosswalk imports are CGHS-only")
        claim.crosswalk_imports = [dict(x) for x in crosswalk_imports
                                   if isinstance(x, dict)]

    # Phase 9.5 Section D: manual Railway items, approved row
    # corrections and safe voids travel with the Railway draft. They are
    # strictly Railway-only — a CGHS claim can never carry them.
    for key, attr in (("railway_manual_items", "railway_manual_items"),
                      ("railway_corrections", "railway_corrections"),
                      ("railway_voids", "railway_voids")):
        value = payload.get(key)
        if value is None:
            continue
        if not isinstance(value, list):
            raise ValueError(f"{key} must be a list")
        if scheme != "railway":
            raise ValueError(
                f"{key} is Railway-only and can never be attached to a "
                "CGHS claim")
        setattr(claim, attr, [dict(x) for x in value if isinstance(x, dict)])

    # Phase 3: flag portal-vs-hospital mismatches (both sources preserved).
    from .portal import detect_conflicts
    claim.source_conflicts = detect_conflicts(claim)

    claim.rate_catalogue_status = (
        "imported_base_column_pending" if scheme == "cghs" else "pending_catalogue"
    )
    return claim


class Handler(BaseHTTPRequestHandler):
    ctx: AppContext = None  # set by make_handler
    server_version = "GovClaimStudio/0.1-phase1"

    # -- helpers ----------------------------------------------------------
    def _send_json(self, obj, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path) -> None:
        if not path.is_file():
            self._send_json({"error": "not found"}, 404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header(
            "Content-Type",
            _CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream"),
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):  # quiet by default
        if os.environ.get("GOVCLAIM_ACCESS_LOG"):
            super().log_message(fmt, *args)

    # -- routes -----------------------------------------------------------
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/") or "/"

        if route in ("/", "/index.html"):
            self._send_file(STATIC_DIR / "index.html")
            return
        if route.startswith("/static/"):
            rel = route[len("/static/"):]
            target = (STATIC_DIR / rel).resolve()
            if str(target).startswith(str(STATIC_DIR.resolve())) and target.is_file():
                self._send_file(target)
            else:
                self._send_json({"error": "not found"}, 404)
            return
        if route == "/api/health":
            self._send_json({
                "status": "ok",
                "phase": 1,
                "app": "GovClaim Studio",
                "cghs_catalogue": self.ctx.cghs_catalogue.status,
                "railway_catalogue": self.ctx.railway_catalogue.status,
            })
            return
        if route == "/api/catalogue/cghs":
            self._send_json(self.ctx.cghs_catalogue.status)
            return
        if route == "/api/catalogue/railway":
            self._send_json(self.ctx.railway_catalogue.status)
            return
        if route == "/api/claims":
            query = parse_qs(parsed.query)
            scheme = (query.get("scheme") or ["cghs"])[0]
            try:
                self._send_json({"claims": self.ctx.store.list(scheme)})
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
            return
        if route == "/api/settings":
            from .settings import (DEFAULT_LETTERHEAD, PRESETS,
                                   load_letterhead)
            self._send_json({
                "letterhead": load_letterhead(),
                "defaults": dict(DEFAULT_LETTERHEAD),
                "presets": PRESETS,
            })
            return
        if route == "/api/settings/letterhead/test-pdf":
            self._handle_letterhead_test_pdf()
            return
        if route == "/api/admin/status":
            self._handle_admin_status()
            return
        if route == "/api/rate-overrides":
            query = parse_qs(parsed.query)
            scheme = (query.get("scheme") or ["cghs"])[0]
            q = (query.get("q") or [""])[0]
            from .overrides import list_overrides
            try:
                rows = list_overrides(scheme, q)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            from .admin import session_active, timeout_seconds
            self._send_json({
                "scheme": scheme,
                "overrides": rows,
                "admin_active": session_active(
                    self.headers.get("X-Admin-Token")),
                "timeout_seconds": timeout_seconds(),
            })
            return
        if route == "/api/local-rates":
            query = parse_qs(parsed.query)
            scheme = (query.get("scheme") or ["cghs"])[0]
            q = (query.get("q") or [""])[0]
            from .local_rates import list_entries
            try:
                rows = list_entries(scheme, q)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            self._send_json({"scheme": scheme, "entries": rows})
            return
        if route == "/api/railway/custom-codes":
            from .railway_workflow import list_custom_codes
            self._send_json({"codes": list_custom_codes()})
            return
        if route.startswith("/api/claims/"):
            parts = route.split("/")  # ['', 'api', 'claims', scheme, id]
            if len(parts) == 5:
                try:
                    claim = self.ctx.store.load(parts[3], parts[4])
                    self._send_json(claim.to_dict())
                except ClaimCipherError as exc:
                    self._send_json({"error": str(exc)}, 500)
                except (ValueError, FileNotFoundError) as exc:
                    self._send_json({"error": str(exc)}, 404)
                return
            if (len(parts) == 7 and parts[5] == "pdf"
                    and parts[6] == "preview"):
                # Phase 8: Preview Draft PDF — always available, clearly
                # marked draft, may carry warnings.
                self._handle_claim_pdf(parts[3], parts[4], finalize=False)
                return
            if (len(parts) == 7 and parts[5] == "pdf"
                    and parts[6] == "standard"):
                # Phase 9.6: Standard Government Bill PDF (Sections A–E).
                self._handle_standard_bill_pdf(parts[3], parts[4])
                return
            if (len(parts) == 6 and parts[5] == "standard-bill"):
                # Phase 9.6: Standard Government Bill JSON (UI preview).
                self._handle_standard_bill_json(parts[3], parts[4])
                return
        if route == "/api/formats/profiles":
            from .extraction.profiles import list_profiles
            self._send_json({"profiles": list_profiles()})
            return
        self._send_json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/")
        if route == "/api/extract":
            self._handle_extract()
            return
        if route == "/api/portal/parse":
            self._handle_portal_parse()
            return
        if route == "/api/bill/compute":
            self._handle_bill_compute()
            return
        if route == "/api/duplicates/analyze":
            self._handle_duplicates_analyze()
            return
        if route == "/api/rates/match":
            self._handle_rates_match()
            return
        if route == "/api/crosswalk/search":
            self._handle_crosswalk_search()
            return
        if route == "/api/catalogue/railway/import":
            self._handle_railway_catalogue_import()
            return
        if route == "/api/catalogue/railway/export":
            self._handle_railway_catalogue_export()
            return
        if route == "/api/settings/letterhead":
            self._handle_letterhead_save()
            return
        if route == "/api/settings/letterhead/reset":
            self._handle_letterhead_reset()
            return
        if route == "/api/admin/setup":
            self._handle_admin_setup()
            return
        if route == "/api/admin/enable":
            self._handle_admin_enable()
            return
        if route == "/api/admin/lock":
            self._handle_admin_lock()
            return
        if route == "/api/admin/pin/change":
            self._handle_admin_pin_change()
            return
        if route == "/api/rate-overrides/add":
            self._handle_override_add()
            return
        if route == "/api/rate-overrides/update":
            self._handle_override_update()
            return
        if route == "/api/rate-overrides/approve":
            self._handle_override_approve()
            return
        if route == "/api/rate-overrides/revoke":
            self._handle_override_revoke()
            return
        if route == "/api/local-rates/add":
            self._handle_local_rate_add()
            return
        if route == "/api/local-rates/update":
            self._handle_local_rate_update()
            return
        if route == "/api/local-rates/deactivate":
            self._handle_local_rate_deactivate()
            return
        if route == "/api/railway/custom-codes/add":
            self._handle_custom_code_add()
            return
        if route == "/api/railway/workflow/correction":
            self._handle_railway_correction()
            return
        if route == "/api/railway/workflow/void":
            self._handle_railway_void()
            return
        if route == "/api/formats/profiles/propose":
            self._handle_profile_propose()
            return
        if route == "/api/formats/profiles/approve":
            self._handle_profile_approve()
            return
        if route == "/api/formats/profiles/reject":
            self._handle_profile_reject()
            return
        if route == "/api/claims":
            self._handle_claim_save()
            return
        if route.startswith("/api/claims/"):
            parts = route.split("/")  # ['', 'api', 'claims', scheme, id, …]
            if (len(parts) == 7 and parts[5] == "corrections"
                    and parts[6] == "patient"):
                # Phase 9.6 Section E: patient-field correction (reason +
                # original preserved; extraction never overwritten).
                self._handle_patient_correction(parts[3], parts[4])
                return
            if (len(parts) == 7 and parts[5] == "corrections"
                    and parts[6] == "undo"):
                # Phase 9.6 Section E: reverse the latest correction.
                self._handle_patient_correction_undo(parts[3], parts[4])
                return
            if (len(parts) == 7 and parts[5] == "pdf"
                    and parts[6] == "final-railway"):
                # Phase 9.5 Section D: internal final Railway bill —
                # built from the hospital PDF source, no portal paste.
                self._handle_final_railway_pdf(parts[3], parts[4])
                return
            if len(parts) == 6 and parts[5] == "duplicates":
                self._handle_claim_duplicates(parts[3], parts[4])
                return
            if len(parts) == 6 and parts[5] == "rates":
                self._handle_claim_rates(parts[3], parts[4])
                return
            if (len(parts) == 7 and parts[5] == "pdf"
                    and parts[6] == "finalize"):
                # Phase 8: Finalize Draft PDF — blocked with explicit
                # reasons while critical review items remain unresolved.
                self._handle_claim_pdf(parts[3], parts[4], finalize=True)
                return
            if len(parts) == 7 and parts[5] == "crosswalk":
                if parts[6] == "import":
                    self._handle_crosswalk_import(parts[3], parts[4])
                    return
                if parts[6] == "export":
                    self._handle_crosswalk_export(parts[3], parts[4])
                    return
        self._send_json({"error": "not found"}, 404)

    def _handle_claim_save(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 5_000_000:
                raise ValueError("missing or oversized body")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("body must be a JSON object")
            _scheme = payload.get("scheme")
            _cat = (self.ctx.railway_catalogue if _scheme == "railway"
                    else self.ctx.cghs_catalogue)
            claim = build_claim(payload, catalogue=_cat)

            # --- HFOS-style saved-bill revisions --------------------------
            # A payload claim_id that resolves to an existing SAME-SCHEME
            # claim updates it in place: the claim_id and the original
            # created_at stay unchanged, `revision` increments by one and
            # the previous document is appended to `revision_history`
            # (audit trail; the snapshot strips its own history so the
            # chain never nests). No id / unknown id / an id belonging to
            # the other scheme → a NEW claim: a cross-scheme id can never
            # load the other scheme's document, and repeated saves of one
            # bill never duplicate it in Saved Bills.
            prior = None
            req_id = payload.get("claim_id")
            if isinstance(req_id, str) and req_id.strip():
                try:
                    prior = self.ctx.store.load(_scheme, req_id.strip())
                except Exception:
                    prior = None
            if prior is not None:
                claim.claim_id = prior.claim_id
                claim.created_at = prior.created_at
                claim.revision = (prior.revision or 1) + 1
                snap = prior.to_dict()
                snap.pop("revision_history", None)
                claim.revision_history = list(
                    prior.revision_history or []) + [{
                        "revision": prior.revision or 1,
                        "saved_at": prior.updated_at,
                        "snapshot": snap,
                    }]
                # Phase 7 (generalized): any claim field the payload never
                # carries keeps its stored value — duplicate decisions,
                # rate mappings, bill-sheet rows, line items, … Fields
                # the payload DOES carry are explicit, including clears
                # (an empty portal_raw is a decision about THIS save).
                provided = set(payload)
                if "portal_raw" in payload:
                    provided.add("portal_paste")
                for fname in claim.__dataclass_fields__:
                    if fname in provided:
                        continue
                    if fname in ("claim_id", "created_at", "updated_at",
                                 "revision", "revision_history",
                                 "source_conflicts", "rate_catalogue_status"):
                        continue   # meta / recomputed on every save
                    setattr(claim, fname, getattr(prior, fname))
                # Status transitions happen outside data saves — a re-save
                # never resets draft/ready/generated back to draft.
                claim.status = prior.status
            path = self.ctx.store.save(claim)
            self._send_json({
                "saved": True,
                "claim_id": claim.claim_id,
                "scheme": claim.scheme,
                "status": claim.status,
                "revision": claim.revision,
                "created_at": claim.created_at,
                "file": str(path.name),
                "source_conflicts": claim.source_conflicts,
            }, 201)
        except (ValueError, InvalidOperation, RateCatalogueError, json.JSONDecodeError) as exc:
            self._send_json({"saved": False, "error": str(exc)}, 400)
        except Exception as exc:  # honest failure, never a fake success
            self._send_json({"saved": False, "error": f"save failed: {exc}"}, 500)


    def _handle_claim_pdf(self, scheme: str, claim_id: str,
                          finalize: bool) -> None:
        """GET  /api/claims/<scheme>/<id>/pdf/preview  → draft PDF (JSON)
        POST /api/claims/<scheme>/<id>/pdf/finalize   → gated draft PDF

        Both return base64 PDF bytes with explicit draft metadata. The
        finalize route returns 409 with every blocking reason when
        critical review items are unresolved, and NEVER reports
        submission_ready=true (no official template exists to verify).
        """
        import base64

        from .pdfgen import (build_claim_pdf, document_meta,
                             prepare_analyses, validate_finalize)

        try:
            claim = self.ctx.store.load(scheme, claim_id)
        except ClaimCipherError as exc:
            self._send_json({"error": str(exc)}, 500)
            return
        except (ValueError, FileNotFoundError) as exc:
            self._send_json({"error": str(exc)}, 404)
            return

        catalogue = (self.ctx.railway_catalogue if scheme == "railway"
                     else self.ctx.cghs_catalogue)
        payload = claim.to_dict()
        try:
            prepared = prepare_analyses(payload, catalogue=catalogue)
            validation = validate_finalize(payload, prepared)
            prepared["validation"] = validation
            if finalize and validation["blocking"]:
                self._send_json({
                    "finalized": False,
                    "submission_ready": False,
                    "error": (f"Finalization blocked \u2014 "
                              f"{len(validation['blocking'])} blocking "
                              "reason(s)"),
                    "blocking": validation["blocking"],
                    "notices": validation["notices"],
                }, 409)
                return
            mode = "finalize" if finalize else "preview"
            # Phase 9.5: saved Letterhead & Print settings apply to the
            # CGHS/Railway draft PDFs on every page.
            from .settings import load_letterhead
            data, pages = build_claim_pdf(payload, prepared, mode=mode,
                                          margins=load_letterhead())
            meta = document_meta(payload, mode)
            self._send_json({
                "finalized": bool(finalize),
                # Draft document only — an official template was never
                # supplied, so this can never claim verified status.
                "submission_ready": False,
                "pdf_base64": base64.b64encode(data).decode("ascii"),
                "filename": meta["filename"],
                "banner": meta["banner"],
                "mode": mode,
                "pages": pages,
                "notices": validation["notices"],
                "warnings": validation["warnings"],
                "blocking": [],
            })
        except Exception as exc:  # honest failure, never a fake success
            self._send_json({"error": f"PDF generation failed: {exc}"}, 500)

    def _handle_portal_parse(self) -> None:
        """POST /api/portal/parse — conservative portal preview parse.

        Body: {"text": str, "portal_corrections": [ ... ] (optional)}.
        Returns the evidenced parse (rows + line evidence + unrecognized
        lines) with corrections applied for preview. Scalar field mappings
        are reported as awaiting a real sample — none are invented.
        """
        from .portal import apply_portal_corrections, parse_portal

        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 1_000_000:
                # drain the body first so the client is not reset mid-send,
                # then answer with an explicit 413 (not a generic 400)
                self.rfile.read(length)
                self._send_json({"error": "text too large (1 MB max)"}, 413)
                return
            if length <= 0:
                raise ValueError("missing body")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("body must be a JSON object")
            text = payload.get("text")
            if not isinstance(text, str):
                raise ValueError("missing 'text' (string)")
            scheme = payload.get("scheme") or "cghs"
            if scheme == "railway":
                # Phase 7: no Railway portal sample → raw capture status
                # only. The CGHS parser is never applied to Railway text.
                self._send_json({
                    "scheme": "railway",
                    "parse_status": "awaiting_sample",
                    "mapping_status": "awaiting_sample",
                    "rows": [],
                    "row_count": 0,
                    "unparsed_lines": 0,
                    "lines": [],
                    "fields": [],
                    "unrecognized": [],
                    "raw_chars": len(text),
                    "note": ("No Railway portal sample supplied — the raw "
                             "text is retained byte-exact by the claim; "
                             "field mappings are not invented and CGHS "
                             "mappings are never applied to Railway."),
                }, 200)
                return
            if scheme != "cghs":
                raise ValueError(f"unknown scheme: {scheme!r}")
            parsed = parse_portal(text)
            corrections = payload.get("portal_corrections")
            if corrections is not None:
                if not isinstance(corrections, list):
                    raise ValueError("portal_corrections must be a list")
                parsed = apply_portal_corrections(
                    parsed, [c for c in corrections if isinstance(c, dict)])
            self._send_json(parsed, 200)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:  # honest failure, never a fake success
            self._send_json({"error": f"parse failed: {exc}"}, 500)

    def _handle_bill_compute(self) -> None:
        """POST /api/bill/compute — the sheet's "Load Into Bill" engine.

        Body: {"scheme": "cghs"|"railway", "rows": [ {code, qty,
        adj_factor, rate, amount, rate_override} ... ]}.

        Every row is resolved against APPROVED sources only (user row
        rate → approved override → Local Rates → scheme catalogue with
        the row's portal rate as the source rate); unknown codes return
        OCR-variant candidates and nothing is ever invented. Money stays
        Decimal end-to-end in app.billsheet.
        """
        from .billsheet import compute_rows

        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                raise ValueError("missing body")
            if length > 1_000_000:
                self.rfile.read(length)
                self._send_json({"error": "rows too large (1 MB max)"},
                                413)
                return
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("body must be a JSON object")
            scheme = payload.get("scheme") or "cghs"
            if scheme not in ("cghs", "railway"):
                raise ValueError(f"unknown scheme: {scheme!r}")
            rows = payload.get("rows")
            if not isinstance(rows, list):
                raise ValueError("missing 'rows' (list)")
            if len(rows) > 5000:
                raise ValueError("too many rows (5000 max)")
            for r in rows:
                if not isinstance(r, dict):
                    raise ValueError("each row must be an object")
            if scheme == "railway":
                catalogue = self.ctx.railway_catalogue
            else:
                catalogue = self.ctx.cghs_catalogue
            self._send_json(
                compute_rows(rows, scheme=scheme, catalogue=catalogue),
                200)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:  # honest failure, never a fake success
            self._send_json({"error": f"compute failed: {exc}"}, 500)

    # ------------------------------------------------------------------
    # Phase 4 — duplicate candidates + reversible merge decisions
    # ------------------------------------------------------------------
    def _handle_duplicates_analyze(self) -> None:
        """POST /api/duplicates/analyze — deterministic candidate analysis.

        Body: {"extraction": <extraction snapshot dict>}. Stateless: nothing
        is merged, stored or changed — candidates/blocks/composites only.
        """
        from .duplicates import analyze
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 5_000_000:
                raise ValueError("missing or oversized body")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("body must be a JSON object")
            extraction = payload.get("extraction")
            if not isinstance(extraction, dict):
                raise ValueError("extraction must be an object")
            self._send_json(analyze(extraction), 200)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": f"analysis failed: {exc}"}, 500)

    def _handle_claim_duplicates(self, scheme: str, claim_id: str) -> None:
        """POST /api/claims/<scheme>/<id>/duplicates — record a review action.

        Body: {"action": approve|reject|keep_separate|undo,
               "candidate_id": str, "note"?: str,
               "acknowledge_missing"?: bool}.

        The server re-runs the deterministic analysis on the claim's own
        extraction snapshot, so approvals can only ever apply to a group the
        current rules allow. Timestamps and history are stamped server-side
        inside the encrypted claim draft. Nothing merges automatically.
        """
        from .duplicates import analyze, build_merged, find_group
        from .models import DuplicateReviewDecision, _now_iso
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 1_000_000:
                raise ValueError("missing or oversized body")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("body must be a JSON object")
            action = body.get("action")
            if action not in ("approve", "reject", "keep_separate", "undo"):
                raise ValueError(
                    "action must be approve|reject|keep_separate|undo")
            candidate_id = str(body.get("candidate_id") or "")
            if not candidate_id:
                raise ValueError("candidate_id is required")
            note = str(body.get("note") or "")
            ack = bool(body.get("acknowledge_missing"))

            claim = self.ctx.store.load(scheme, claim_id)
            if claim.extraction is None:
                self._send_json(
                    {"error": "claim has no extraction snapshot to analyse"},
                    409)
                return
            group = find_group(analyze(claim.extraction), candidate_id)
            if group is None:
                self._send_json(
                    {"error": "unknown candidate for this extraction"},
                    404)
                return
            now = _now_iso()
            existing = next(
                (d for d in claim.duplicate_decisions
                 if d.candidate_id == candidate_id), None)

            def _identity(g):
                ev = g["evidence"]
                return {
                    "base_name": g["base_name"],
                    "department": g["department"],
                    "payer_group": g["payer_group"],
                    "strengths": ev["strengths_present"],
                    "forms": ev["forms_present"],
                    "units": ev["units_present"],
                    "packs": ev["packs_present"],
                    "confidence": g["confidence"],
                    "missing": g["missing"],
                }

            if action == "approve":
                if not group["mergeable"]:
                    self._send_json({
                        "error": "blocked by identity safeguards — "
                                 "different rows are never merged",
                        "reasons": group["block_reasons"],
                    }, 409)
                    return
                if group["confidence"] == "review" and not ack:
                    self._send_json({
                        "error": "identity evidence incomplete — missing "
                                 "strength/form/unit raises the review "
                                 "requirement; resend with "
                                 "acknowledge_missing=true to approve",
                        "missing": group["missing"],
                    }, 422)
                    return
                if (existing is not None
                        and existing.decision == "approved"
                        and existing.status == "active"):
                    self._send_json(
                        {"error": "already approved — undo first"}, 409)
                    return
                merged = build_merged(
                    group, at=now, by="user",
                    previous=existing.merged if existing else None)
                event = {"action": "approve", "at": now, "by": "user",
                         "note": note}
                if existing is not None:
                    existing.decision = "approved"
                    existing.status = "active"
                    existing.merged = merged
                    existing.decided_at = now
                    existing.decided_by = "user"
                    existing.identity = _identity(group)
                    existing.original_rows = group["rows"]
                    if note:
                        existing.note = note
                    existing.history.append(event)
                else:
                    claim.duplicate_decisions.append(
                        DuplicateReviewDecision(
                            scheme=scheme, candidate_id=candidate_id,
                            identity=_identity(group), decision="approved",
                            decided_at=now, decided_by="user",
                            original_rows=group["rows"], note=note,
                            status="active", merged=merged,
                            history=[event]))
            elif action in ("reject", "keep_separate"):
                decision_val = ("rejected" if action == "reject"
                                else "kept_separate")
                if (existing is not None
                        and existing.decision == "approved"
                        and existing.status == "active"):
                    self._send_json(
                        {"error": "an active merge exists — undo it first "
                                  "(merges are never replaced silently)"},
                        409)
                    return
                event = {"action": action, "at": now, "by": "user",
                         "note": note}
                if existing is not None:
                    existing.decision = decision_val
                    existing.status = "active"
                    existing.merged = None
                    existing.decided_at = now
                    if note:
                        existing.note = note
                    existing.history.append(event)
                else:
                    claim.duplicate_decisions.append(
                        DuplicateReviewDecision(
                            scheme=scheme, candidate_id=candidate_id,
                            identity=_identity(group), decision=decision_val,
                            decided_at=now, decided_by="user",
                            original_rows=group["rows"], note=note,
                            history=[event]))
            else:  # undo
                if (existing is None or existing.decision != "approved"
                        or existing.status != "active"):
                    self._send_json(
                        {"error": "no active merge to undo"}, 409)
                    return
                existing.status = "undone"
                existing.decided_at = now
                if note:
                    existing.note = note
                # merged stays as audit material; status=undone means it is
                # never treated as applied again without a new approval
                existing.history.append(
                    {"action": "undo", "at": now, "by": "user", "note": note})

            self.ctx.store.save(claim)
            self._send_json({
                "ok": True,
                "claim_id": claim.claim_id,
                "action": action,
                "decisions": [d.to_dict() for d in claim.duplicate_decisions],
            }, 200)
        except FileNotFoundError as exc:
            self._send_json({"error": f"claim not found: {exc}"}, 404)
        except ClaimCipherError as exc:
            self._send_json({"error": str(exc)}, 500)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": f"duplicate action failed: {exc}"}, 500)

    # ------------------------------------------------------------------
    # Phase 5 — CGHS rate matching (procedure-only ward calculation)
    # ------------------------------------------------------------------
    def _handle_rates_match(self) -> None:
        """POST /api/rates/match — stateless classification + matching.

        Body: {"extraction": dict, "scheme": "cghs"|"railway" (default
        cghs), "ward": general|semi|private (default semi),
        "rate_mappings": [ ... ] (optional, from a saved claim)}.

        Never stores, never approves, never computes a production rate —
        the Semi-Private base-rate column is unconfirmed, so responses
        carry reference rates only with production_enabled=false.
        Railway requests return its pending status with zero CGHS data.
        """
        from .rates import WARD_MULTIPLIERS, match_extraction
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 5_000_000:
                raise ValueError("missing or oversized body")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("body must be a JSON object")
            scheme = payload.get("scheme") or "cghs"
            if scheme == "railway":
                rw = self.ctx.railway_catalogue
                if len(rw) == 0:
                    # complete separation: no CGHS record is ever read here
                    self._send_json({
                        "scheme": "railway",
                        "status": rw.status.get("status"),
                        "items": [],
                        "stats": {},
                        "classification_stats": {},
                        "coverage": {},
                        "base_rate_column": None,
                        "production_enabled": False,
                        "rate_columns": [],
                        "note": "Railway rate matching pending — catalogue "
                                "not supplied; no CGHS rates are used and "
                                "none are fabricated",
                    }, 200)
                    return
                # Phase 7: match against the USER-IMPORTED Railway
                # catalogue only. Production stays disabled (no confirmed
                # base-rate structure).
                ward = payload.get("ward") or "semi"
                if ward not in WARD_MULTIPLIERS:
                    raise ValueError(f"unknown ward: {ward!r}")
                extraction = payload.get("extraction")
                if not isinstance(extraction, dict):
                    raise ValueError("extraction must be an object")
                mappings = payload.get("rate_mappings") or []
                if not isinstance(mappings, list):
                    raise ValueError("rate_mappings must be a list")
                analysis = match_extraction(extraction, rw,
                                            rate_mappings=mappings,
                                            ward=ward)
                analysis["scheme"] = "railway"
                analysis["catalogue"] = rw.status
                analysis["rate_columns"] = list(rw.columns)
                analysis["note"] = (
                    "Railway catalogue match — original columns preserved; "
                    "production calculation disabled until the Railway "
                    "base-rate structure is inspected and confirmed")
                self._send_json(analysis, 200)
                return
            if scheme != "cghs":
                raise ValueError(f"unknown scheme: {scheme!r}")
            ward = payload.get("ward") or "semi"
            if ward not in WARD_MULTIPLIERS:
                raise ValueError(f"unknown ward: {ward!r}")
            extraction = payload.get("extraction")
            if not isinstance(extraction, dict):
                raise ValueError("extraction must be an object")
            mappings = payload.get("rate_mappings") or []
            if not isinstance(mappings, list):
                raise ValueError("rate_mappings must be a list")
            self._send_json(match_extraction(
                extraction, self.ctx.cghs_catalogue,
                rate_mappings=mappings, ward=ward), 200)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": f"rate match failed: {exc}"}, 500)

    def _handle_claim_rates(self, scheme: str, claim_id: str) -> None:
        """POST /api/claims/<scheme>/<id>/rates — record a manual mapping
        decision (approve/reject/revise) with server-stamped history.

        Body: {"action": approve|reject, "item_ref": {dept_index,
        item_index}, "catalogue_code"?, "note"?, "via"?: "match"|
        "crosswalk"}. Default via="match" keeps the Phase 5 gate: the code
        must be among the deterministic match candidates. via="crosswalk"
        records an explicit workbench decision against ANY catalogue
        record and REQUIRES a non-empty reason — still a human action,
        never automatic. No rate is calculated while the base-rate column
        is unconfirmed.
        """
        from .rates import match_extraction
        from .models import _now_iso
        try:
            # Scheme selection: Railway decisions may only ever validate
            # against the imported RAILWAY catalogue (CGHS is forbidden);
            # the crosswalk workbench remains CGHS-only.
            if scheme == "cghs":
                catalogue = self.ctx.cghs_catalogue
            elif scheme == "railway":
                if len(self.ctx.railway_catalogue) == 0:
                    self._send_json({
                        "error": "Railway rate matching is pending its own "
                                 "catalogue — CGHS mappings do not apply",
                    }, 409)
                    return
                catalogue = self.ctx.railway_catalogue
            else:
                self._send_json({"error": "unknown scheme"}, 404)
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 1_000_000:
                raise ValueError("missing or oversized body")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("body must be a JSON object")
            action = body.get("action")
            if action not in ("approve", "reject"):
                raise ValueError("action must be approve|reject")
            ref = body.get("item_ref")
            if not isinstance(ref, dict) or ref.get("dept_index") is None \
                    or ref.get("item_index") is None:
                raise ValueError("item_ref with dept_index/item_index required")
            note = str(body.get("note") or "").strip()
            code = str(body.get("catalogue_code") or "")
            via = str(body.get("via") or "match")
            if via not in ("match", "crosswalk"):
                raise ValueError("via must be match|crosswalk")
            if scheme == "railway" and via != "match":
                self._send_json({
                    "error": "the crosswalk workbench is CGHS-only — "
                             "Railway mappings come only from Railway "
                             "match candidates"}, 409)
                return

            claim = self.ctx.store.load(scheme, claim_id)
            if claim.extraction is None:
                self._send_json(
                    {"error": "claim has no extraction snapshot"}, 409)
                return
            analysis = match_extraction(
                claim.extraction, catalogue,
                rate_mappings=claim.rate_mappings,
                ward=claim.ward_category or "semi")
            key = (ref.get("dept_index"), ref.get("item_index"))
            target = next((i for i in analysis["items"]
                           if (i["ref"]["dept_index"],
                               i["ref"]["item_index"]) == key), None)
            if target is None:
                self._send_json(
                    {"error": "item is not a classified procedure in this "
                              "extraction"}, 404)
                return
            now = _now_iso()
            entry_ref = target["ref"]
            existing = next(
                (m for m in claim.rate_mappings
                 if isinstance(m, dict)
                 and (m.get("item_ref") or {}).get("dept_index") == key[0]
                 and (m.get("item_ref") or {}).get("item_index") == key[1]),
                None)
            _src = claim.extraction.get("source") or {}
            source_file = str(_src.get("filename")
                              or _src.get("source_file") or "")
            bill_ref = {"claim_id": claim.claim_id,
                        "source_file": source_file}
            hospital = target["hospital"]

            def _base_entry(status: str) -> dict:
                """Shared Phase 6 record: every field the crosswalk model
                requires, originals kept verbatim and independent."""
                return {
                    "mapping_id": ((existing or {}).get("mapping_id")
                               or "m-" + __import__("uuid").uuid4().hex[:8]),
                    "item_ref": dict(entry_ref),
                    "hospital_description": hospital["description_raw"],
                    "hospital_code": hospital.get("service_code", ""),
                    "department": entry_ref.get("department", ""),
                    "payer_group": entry_ref.get("section", ""),
                    "bill_reference": bill_ref,
                    "normalized_description": target["match"]["evidence"]
                        .get("normalized", ""),
                    "catalogue_code": None,
                    "catalogue_description": None,
                    "catalogue_rates": None,
                    "catalogue_speciality": None,
                    "method": target["match"]["method"],
                    "evidence": dict(target["match"]["evidence"]),
                    "reason": note,
                    "note": note,
                    "status": status,
                    "approved_at": None,
                    "decided_at": now,
                    "approved_by": "user",
                    "version": (int((existing or {}).get("version") or 1)
                                + (1 if existing else 0)),
                    "candidates": target["match"]["candidates"],
                    "history": list((existing or {}).get("history") or []),
                }

            if action == "approve":
                if not code:
                    raise ValueError("catalogue_code is required to approve")
                try:
                    record = catalogue.get(code)
                except KeyError:
                    self._send_json({"error": f"unknown catalogue code {code}"},
                                    400)
                    return
                allowed = {c["code"] for c in target["match"]["candidates"]}
                if via == "crosswalk":
                    # explicit workbench approval: any catalogue record may
                    # be chosen, but the decision needs a recorded reason
                    if not note:
                        self._send_json(
                            {"error": "crosswalk approval requires a "
                                      "non-empty reason"}, 400)
                        return
                else:
                    if not allowed:
                        self._send_json({
                            "error": "no catalogue candidates for this item "
                                     "— a rate can never be assigned "
                                     "without match evidence"}, 409)
                        return
                    if code not in allowed:
                        self._send_json({
                            "error": f"code {code} is not among the current "
                                     "candidates",
                            "candidates": sorted(allowed)}, 409)
                        return
                if existing is not None and \
                        existing.get("status") == "approved" and \
                        existing.get("catalogue_code") == code:
                    self._send_json(
                        {"error": "already approved with this code — no "
                                  "change to record (history must stay "
                                  "explicit)"}, 409)
                    return
                entry = _base_entry("approved")
                entry["catalogue_code"] = code
                entry["catalogue_description"] = record.description
                # Phase 7: CGHS records keep the three printed columns;
                # Railway records keep their ORIGINAL imported headers and
                # cell text — never renamed to CGHS column names.
                from .rates import _rates_of
                entry["catalogue_rates"] = _rates_of(record)
                entry["catalogue_speciality"] = record.speciality
                entry["approved_at"] = now
                entry["method"] = ("crosswalk_manual" if via == "crosswalk"
                                   else target["match"]["method"])
                entry["evidence"]["via"] = via
                if via == "crosswalk":
                    entry["evidence"]["selected_from"] = "catalogue_search"
                if existing is None:
                    entry["history"] = [{
                        "action": "approve", "at": now, "by": "user",
                        "note": note, "via": via}]
                    claim.rate_mappings.append(entry)
                else:
                    prev = existing.get("catalogue_code")
                    if existing.get("status") == "approved" and prev != code:
                        entry["history"].append({
                            "action": "revise", "at": now, "by": "user",
                            "note": note, "via": via,
                            "previous_code": prev,
                            "previous_version":
                                int(existing.get("version") or 1)})
                    else:
                        entry["history"].append({
                            "action": "approve", "at": now, "by": "user",
                            "note": note, "via": via,
                            "previous_status": existing.get("status")})
                    claim.rate_mappings[
                        claim.rate_mappings.index(existing)] = entry
            else:  # reject — explicit, reversible via later approval
                entry = _base_entry("rejected")
                if existing is not None:
                    entry["method"] = existing.get("method") or \
                        target["match"]["method"]
                if existing is None:
                    entry["history"] = [{"action": "reject", "at": now,
                                         "by": "user", "note": note}]
                    claim.rate_mappings.append(entry)
                else:
                    entry["catalogue_code"] = existing.get("catalogue_code")
                    entry["catalogue_description"] = existing.get(
                        "catalogue_description")
                    entry["catalogue_rates"] = existing.get("catalogue_rates")
                    entry["catalogue_speciality"] = existing.get(
                        "catalogue_speciality")
                    entry["approved_at"] = existing.get("approved_at")
                    entry["status"] = "rejected"
                    entry["history"].append({
                        "action": "reject", "at": now, "by": "user",
                        "note": note,
                        "previous_status": existing.get("status")})
                    claim.rate_mappings[
                        claim.rate_mappings.index(existing)] = entry

            self.ctx.store.save(claim)
            self._send_json({
                "ok": True,
                "claim_id": claim.claim_id,
                "action": action,
                "via": via,
                "base_rate_column": None,
                "production_enabled": False,
                "rate_mappings": claim.rate_mappings,
                "item": target,
            }, 200)
        except FileNotFoundError as exc:
            self._send_json({"error": f"claim not found: {exc}"}, 404)
        except ClaimCipherError as exc:
            self._send_json({"error": str(exc)}, 500)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": f"rate action failed: {exc}"}, 500)

    # ------------------------------------------------------------------
    # Phase 7 — Railway rate catalogue import / export (independent)
    # ------------------------------------------------------------------
    def _handle_railway_catalogue_import(self) -> None:
        """POST /api/catalogue/railway/import — controlled CSV import of
        the user's OWN Railway rate list.

        Body: {"csv_text": str, "source": str?, "column_map":
        {code?, description?, speciality?}?, "commit": bool}. Preview
        (default) validates and reports without storing; commit imports
        only clean rows — duplicates and conflicts are reported and
        skipped, never auto-resolved, and the base-rate structure is
        never assumed (base_rate_column stays None).
        """
        from .models import _now_iso
        from .railway_rates import (apply_import, parse_railway_csv,
                                    preview_import)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 5_000_000:
                raise ValueError("missing or oversized body")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("body must be a JSON object")
            csv_text = body.get("csv_text")
            if not isinstance(csv_text, str):
                raise ValueError("csv_text is required")
            commit = bool(body.get("commit"))
            source = str(body.get("source") or "manual upload").strip() \
                or "manual upload"
            column_map = body.get("column_map")
            if column_map is not None and not isinstance(column_map, dict):
                raise ValueError("column_map must be an object")

            now = _now_iso()
            parsed = parse_railway_csv(csv_text)
            preview = preview_import(
                parsed, column_map, self.ctx.railway_catalogue,
                source=source, now=now)
            if not commit:
                self._send_json({
                    "commit": False,
                    "preview": preview,
                    "catalogue": self.ctx.railway_catalogue.status,
                    "note": "preview only — nothing imported; duplicate "
                            "and conflicting rows are never auto-resolved",
                }, 200)
                return
            result = apply_import(preview, self.ctx.railway_catalogue,
                                  source=source, now=now)
            self._send_json({
                "commit": True,
                "preview": preview,
                "applied": result["applied"],
                "skipped": result["skipped"],
                "catalogue": self.ctx.railway_catalogue.status,
                "note": "imported with original columns preserved — "
                        "base-rate structure unconfirmed, production "
                        "calculations remain disabled",
            }, 200)
        except (ValueError, TypeError, json.JSONDecodeError,
                RateCatalogueError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self._send_json(
                {"error": f"railway catalogue import failed: {exc}"}, 500)

    def _handle_railway_catalogue_export(self) -> None:
        """POST /api/catalogue/railway/export — export the validated,
        imported Railway records (original columns kept)."""
        from .railway_rates import export_records_csv
        try:
            if len(self.ctx.railway_catalogue) == 0:
                self._send_json({
                    "error": "Railway catalogue is pending — nothing to "
                             "export yet"},
                    409)
                return
            csv_text, n = export_records_csv(self.ctx.railway_catalogue)
            self._send_json({
                "csv": csv_text,
                "rows": n,
                "columns": list(self.ctx.railway_catalogue.columns),
                "filename": "railway_catalogue_export.csv",
                "catalogue": self.ctx.railway_catalogue.status,
            }, 200)
        except (ValueError, RateCatalogueError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self._send_json(
                {"error": f"railway catalogue export failed: {exc}"}, 500)

    def _handle_crosswalk_search(self) -> None:
        """POST /api/crosswalk/search — stateless search across the
        1,998 CGHS catalogue records (code / description / speciality).
        Returns all three rate columns per record. Search never stores,
        never approves, never maps anything."""
        from .rates import search_catalogue
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 100_000:
                raise ValueError("missing or oversized body")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("body must be a JSON object")
            self._send_json(search_catalogue(
                self.ctx.cghs_catalogue,
                query=str(body.get("query") or ""),
                speciality=body.get("speciality") or None,
                limit=body.get("limit", 25)), 200)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": f"crosswalk search failed: {exc}"}, 500)

    def _handle_crosswalk_import(self, scheme: str, claim_id: str) -> None:
        """POST /api/claims/<scheme>/<id>/crosswalk/import — two-step CSV
        import: mode preview (default) validates and shows the result
        WITHOUT storing anything; mode commit re-validates and stores the
        valid rows as status ``pending`` — an import never approves a
        mapping. Every batch records source + date in
        claim.crosswalk_imports; each row's provenance is embedded in the
        mapping entry itself.
        """
        from .rates import (apply_import_rows, build_import_preview,
                            parse_crosswalk_csv)
        from .models import _now_iso
        try:
            if scheme != "cghs":
                self._send_json({
                    "error": "crosswalk import is CGHS-only — Railway "
                             "keeps its own pending catalogue"}, 409)
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 5_000_000:
                raise ValueError("missing or oversized body")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("body must be a JSON object")
            csv_text = body.get("csv_text")
            if not isinstance(csv_text, str):
                raise ValueError("csv_text is required")
            commit = bool(body.get("commit"))
            source = str(body.get("source") or "manual paste").strip() \
                or "manual paste"

            claim = self.ctx.store.load(scheme, claim_id)
            if claim.extraction is None:
                self._send_json(
                    {"error": "claim has no extraction snapshot"}, 409)
                return
            now = _now_iso()
            rows = parse_crosswalk_csv(csv_text)
            preview = build_import_preview(
                rows, claim.extraction, self.ctx.cghs_catalogue,
                claim.rate_mappings, source=source, now=now)
            if not commit:
                self._send_json({
                    "commit": False,
                    "preview": preview,
                    "note": "preview only — nothing stored; imported rows "
                            "are never approved automatically",
                    "base_rate_column": None,
                    "production_enabled": False,
                }, 200)
                return
            result = apply_import_rows(
                preview, claim.rate_mappings, source=source, now=now)
            claim.crosswalk_imports.append({
                "source": source,
                "at": now,
                "summary": preview["summary"],
                "applied": result["applied"],
                "skipped": result["skipped"],
            })
            self.ctx.store.save(claim)
            self._send_json({
                "commit": True,
                "preview": preview,
                "applied": result["applied"],
                "skipped": result["skipped"],
                "rate_mappings": claim.rate_mappings,
                "crosswalk_imports": claim.crosswalk_imports,
                "base_rate_column": None,
                "production_enabled": False,
                "note": "imported rows are status=pending — explicit "
                        "approval still required in the workbench",
            }, 200)
        except FileNotFoundError as exc:
            self._send_json({"error": f"claim not found: {exc}"}, 404)
        except ClaimCipherError as exc:
            self._send_json({"error": str(exc)}, 500)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self._send_json(
                {"error": f"crosswalk import failed: {exc}"}, 500)

    def _handle_crosswalk_export(self, scheme: str, claim_id: str) -> None:
        """POST /api/claims/<scheme>/<id>/crosswalk/export — CSV export
        of stored mappings for backup/review (default: approved only)."""
        from .rates import export_mappings_csv
        try:
            if scheme != "cghs":
                self._send_json({
                    "error": "crosswalk export is CGHS-only"}, 409)
                return
            length = int(self.headers.get("Content-Length") or 0)
            body = {}
            if length:
                if length > 1_000_000:
                    raise ValueError("oversized body")
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(body, dict):
                    raise ValueError("body must be a JSON object")
            status_filter = str(body.get("status_filter") or "approved")
            if status_filter not in ("approved", "all", "pending",
                                     "rejected"):
                raise ValueError(
                    "status_filter must be approved|pending|rejected|all")
            claim = self.ctx.store.load(scheme, claim_id)
            csv_text, n = export_mappings_csv(claim.rate_mappings,
                                              status_filter)
            self._send_json({
                "csv": csv_text,
                "rows": n,
                "status_filter": status_filter,
                "filename": f"{claim_id}_crosswalk_{status_filter}.csv",
                "base_rate_column": None,
                "production_enabled": False,
            }, 200)
        except FileNotFoundError as exc:
            self._send_json({"error": f"claim not found: {exc}"}, 404)
        except ClaimCipherError as exc:
            self._send_json({"error": str(exc)}, 500)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self._send_json(
                {"error": f"crosswalk export failed: {exc}"}, 500)

    def _handle_extract(self) -> None:
        """POST /api/extract — run Phase 2 extraction on an uploaded PDF.

        Body: {"filename": str, "data": base64 str, "scheme": "cghs"|"railway"}.
        The PDF bytes stay in memory (io.BytesIO) — uploaded patient PDFs are
        never written to disk; the response is the full evidenced
        ExtractionResult.
        """
        import base64
        import io

        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 7_000_000:
                raise ValueError("missing or oversized body (base64 PDF must be under 5 MB)")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("body must be a JSON object")
            data = payload.get("data")
            if not isinstance(data, str) or not data:
                raise ValueError("missing 'data' (base64 PDF)")
            scheme = payload.get("scheme") or "cghs"
            if scheme not in ("cghs", "railway"):
                raise ValueError(f"unknown scheme: {scheme!r}")
            filename = str(payload.get("filename") or "upload.pdf")
            if not filename.lower().endswith(".pdf"):
                raise ValueError("only PDF uploads are supported")
            try:
                raw = base64.b64decode(data, validate=True)
            except Exception as exc:
                raise ValueError(f"invalid base64 PDF data: {exc}") from exc
            if len(raw) > 5_000_000:
                raise ValueError("PDF exceeds the 5 MB limit")
            if not raw.startswith(b"%PDF"):
                raise ValueError("decoded file is not a PDF")

            from .extraction import extract_bill

            # In-memory extraction: no temporary file, nothing persisted.
            result = extract_bill(io.BytesIO(raw), scheme=scheme,
                                  filename=filename)
            out = result.to_dict()
            out["source"]["filename"] = filename  # keep the client's name
            self._send_json(out, 200)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:  # honest failure, never a fake success
            self._send_json({"error": f"extraction failed: {exc}"}, 500)


    # ------------------------------------------------------------------
    # Phase 9.5 — Settings / Admin & Rates / Local Rates / final Railway
    # ------------------------------------------------------------------
    def _read_body_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 5_000_000:
            raise ValueError("missing or oversized body")
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("body must be a JSON object")
        return payload

    def _require_admin(self):
        """Admin Mode gate for every rate-editing action. Returns the
        session token, or None after sending a 403 (normal mode keeps
        master rate editing LOCKED)."""
        from .admin import session_active
        token = self.headers.get("X-Admin-Token")
        if not session_active(token):
            self._send_json({
                "error": "admin_required",
                "message": ("Admin Mode is disabled — master rate "
                            "editing is locked. Enable Admin Mode with "
                            "your private PIN first."),
            }, 403)
            return None
        return token

    # -- Letterhead & Print settings -------------------------------------
    def _handle_letterhead_save(self) -> None:
        from .settings import LetterheadError, save_letterhead
        try:
            payload = self._read_body_json()
            margins = payload.get("letterhead", payload)
            saved = save_letterhead(margins)
            self._send_json({"saved": True, "letterhead": saved})
        except LetterheadError as exc:
            self._send_json({"saved": False, "error": str(exc)}, 400)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"saved": False, "error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"saved": False,
                             "error": f"save failed: {exc}"}, 500)

    def _handle_letterhead_reset(self) -> None:
        from .settings import reset_letterhead
        try:
            saved = reset_letterhead()
            self._send_json({"reset": True, "letterhead": saved})
        except Exception as exc:
            self._send_json({"reset": False,
                             "error": f"reset failed: {exc}"}, 500)

    def _handle_letterhead_test_pdf(self) -> None:
        import base64
        from .pdfgen import build_letterhead_test_pdf
        from .settings import load_letterhead
        try:
            data, pages = build_letterhead_test_pdf(load_letterhead())
            self._send_json({
                "pdf_base64": base64.b64encode(data).decode("ascii"),
                "filename": "letterhead_test_print.pdf",
                "pages": pages,
            })
        except Exception as exc:
            self._send_json({"error": f"test print failed: {exc}"}, 500)

    # -- Admin & Rates ----------------------------------------------------
    def _handle_admin_status(self) -> None:
        from .admin import pin_is_set, session_active, timeout_seconds
        token = self.headers.get("X-Admin-Token")
        self._send_json({
            "pin_set": pin_is_set(),
            "admin_active": session_active(token),
            "timeout_seconds": timeout_seconds(),
            # No default PIN exists — the owner creates the first one.
            "default_pin": None,
        })

    def _handle_admin_setup(self) -> None:
        from .admin import AdminError, setup_pin
        try:
            payload = self._read_body_json()
            result = setup_pin(payload.get("pin"),
                              payload.get("confirm_pin"))
            self._send_json({"setup": True, **result})
        except AdminError as exc:
            self._send_json({"setup": False, "error": str(exc)}, 400)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"setup": False, "error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"setup": False,
                             "error": f"setup failed: {exc}"}, 500)

    def _handle_admin_enable(self) -> None:
        from .admin import AdminAuthError, AdminError, enable_session
        try:
            payload = self._read_body_json()
            result = enable_session(payload.get("pin"))
            self._send_json(result)
        except AdminAuthError as exc:
            self._send_json({"error": str(exc)}, 403)
        except AdminError as exc:
            self._send_json({"error": str(exc)}, 400)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": f"enable failed: {exc}"}, 500)

    def _handle_admin_lock(self) -> None:
        from .admin import lock_session
        token = self.headers.get("X-Admin-Token")
        locked = lock_session(token)
        self._send_json({"locked": locked, "admin_active": False})

    def _handle_admin_pin_change(self) -> None:
        from .admin import (AdminAuthError, AdminError, change_pin,
                            session_active)
        token = self.headers.get("X-Admin-Token")
        if not session_active(token):
            self._send_json({
                "error": "admin_required",
                "message": "enable Admin Mode before changing the PIN",
            }, 403)
            return
        try:
            payload = self._read_body_json()
            result = change_pin(payload.get("current_pin"),
                                payload.get("new_pin"),
                                payload.get("confirm_new_pin"))
            self._send_json(result)
        except AdminAuthError as exc:
            self._send_json({"error": str(exc)}, 403)
        except AdminError as exc:
            self._send_json({"error": str(exc)}, 400)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": f"change failed: {exc}"}, 500)

    # -- Master Rate Overrides (admin-gated) ------------------------------
    def _handle_override_add(self) -> None:
        if self._require_admin() is None:
            return
        from .overrides import OverrideError, add_override
        try:
            payload = self._read_body_json()
            rec = add_override(payload.get("scheme") or "cghs",
                               payload.get("code"),
                               payload.get("override_rate"),
                               payload.get("reason"))
            self._send_json({"created": True, "override": rec}, 201)
        except OverrideError as exc:
            self._send_json({"created": False, "error": str(exc)}, 400)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"created": False, "error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"created": False,
                             "error": f"create failed: {exc}"}, 500)

    def _handle_override_update(self) -> None:
        if self._require_admin() is None:
            return
        from .overrides import OverrideError, edit_override
        try:
            payload = self._read_body_json()
            rec = edit_override(
                payload.get("scheme") or "cghs",
                payload.get("override_id"),
                override_rate=payload.get("override_rate"),
                reason=payload.get("reason"))
            self._send_json({"updated": True, "override": rec})
        except OverrideError as exc:
            self._send_json({"updated": False, "error": str(exc)}, 400)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"updated": False, "error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"updated": False,
                             "error": f"update failed: {exc}"}, 500)

    def _handle_override_approve(self) -> None:
        if self._require_admin() is None:
            return
        from .overrides import OverrideError, approve_override
        try:
            payload = self._read_body_json()
            rec = approve_override(payload.get("scheme") or "cghs",
                                   payload.get("override_id"))
            self._send_json({"approved": True, "override": rec})
        except OverrideError as exc:
            self._send_json({"approved": False, "error": str(exc)}, 400)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"approved": False, "error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"approved": False,
                             "error": f"approve failed: {exc}"}, 500)

    def _handle_override_revoke(self) -> None:
        if self._require_admin() is None:
            return
        from .overrides import OverrideError, revoke_override
        try:
            payload = self._read_body_json()
            rec = revoke_override(payload.get("scheme") or "cghs",
                                  payload.get("override_id"),
                                  payload.get("reason"))
            self._send_json({"revoked": True, "override": rec})
        except OverrideError as exc:
            self._send_json({"revoked": False, "error": str(exc)}, 400)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"revoked": False, "error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"revoked": False,
                             "error": f"revoke failed: {exc}"}, 500)

    # -- Local Rates ------------------------------------------------------
    def _handle_local_rate_add(self) -> None:
        from .local_rates import LocalRateError, add_entry
        try:
            payload = self._read_body_json()
            rec = add_entry(payload.get("scheme") or "cghs",
                            payload.get("code"),
                            payload.get("description"),
                            payload.get("rate"),
                            reason=payload.get("reason") or "")
            self._send_json({"created": True, "entry": rec}, 201)
        except LocalRateError as exc:
            self._send_json({"created": False, "error": str(exc)}, 400)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"created": False, "error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"created": False,
                             "error": f"create failed: {exc}"}, 500)

    def _handle_local_rate_update(self) -> None:
        from .local_rates import LocalRateError, edit_entry
        try:
            payload = self._read_body_json()
            rec = edit_entry(payload.get("scheme") or "cghs",
                             payload.get("code"),
                             description=payload.get("description"),
                             rate=payload.get("rate"),
                             reason=payload.get("reason") or "")
            self._send_json({"updated": True, "entry": rec})
        except LocalRateError as exc:
            self._send_json({"updated": False, "error": str(exc)}, 400)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"updated": False, "error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"updated": False,
                             "error": f"update failed: {exc}"}, 500)

    def _handle_local_rate_deactivate(self) -> None:
        from .local_rates import LocalRateError, set_active
        try:
            payload = self._read_body_json()
            activate = payload.get("activate") is True
            rec = set_active(payload.get("scheme") or "cghs",
                             payload.get("code"),
                             active=activate,
                             confirm=payload.get("confirm") is True,
                             reason=payload.get("reason") or "")
            self._send_json({("activated" if activate else "deactivated"):
                            True, "entry": rec})
        except LocalRateError as exc:
            self._send_json({"deactivated": False, "error": str(exc)}, 400)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"deactivated": False, "error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"deactivated": False,
                             "error": f"deactivate failed: {exc}"}, 500)

    # -- Railway custom codes --------------------------------------------
    def _handle_custom_code_add(self) -> None:
        from .railway_workflow import (RailwayWorkflowError,
                                       add_custom_code)
        try:
            payload = self._read_body_json()
            rec = add_custom_code(payload)
            self._send_json({"saved": True, "code": rec}, 201)
        except RailwayWorkflowError as exc:
            self._send_json({"saved": False, "error": str(exc)}, 400)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"saved": False, "error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"saved": False,
                             "error": f"save failed: {exc}"}, 500)

    # -- Railway workflow records (validated server-side) ------------------
    def _handle_railway_correction(self) -> None:
        """Validate a row correction against the extraction snapshot and
        return the audited record (original + approved corrected values,
        reason, user, datetime). The extraction itself is never modified.
        """
        from .railway_workflow import (RailwayWorkflowError,
                                       make_correction)
        try:
            payload = self._read_body_json()
            extraction = payload.get("extraction")
            if not isinstance(extraction, dict):
                raise RailwayWorkflowError("extraction snapshot required")
            rec = make_correction(
                extraction,
                int(payload.get("dept_index")),
                int(payload.get("item_index")),
                payload.get("changes") or {},
                payload.get("reason") or "",
                by=str(payload.get("user") or "user"))
            self._send_json({"created": True, "correction": rec}, 201)
        except RailwayWorkflowError as exc:
            self._send_json({"created": False, "error": str(exc)}, 400)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"created": False, "error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"created": False,
                             "error": f"correction failed: {exc}"}, 500)

    def _handle_railway_void(self) -> None:
        """Safe void/cancel with a mandatory reason — the row stays in
        the extraction as evidence and is only excluded from the
        consolidated bill."""
        from .railway_workflow import RailwayWorkflowError, make_void
        try:
            payload = self._read_body_json()
            extraction = payload.get("extraction")
            if not isinstance(extraction, dict):
                raise RailwayWorkflowError("extraction snapshot required")
            rec = make_void(
                extraction,
                int(payload.get("dept_index")),
                int(payload.get("item_index")),
                payload.get("reason") or "",
                by=str(payload.get("user") or "user"))
            self._send_json({"created": True, "void": rec}, 201)
        except RailwayWorkflowError as exc:
            self._send_json({"created": False, "error": str(exc)}, 400)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"created": False, "error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"created": False,
                             "error": f"void failed: {exc}"}, 500)

    # -- Final internal Railway bill --------------------------------------
    def _handle_final_railway_pdf(self, scheme: str, claim_id: str) -> None:
        """POST /api/claims/railway/<id>/pdf/final-railway

        Builds FINAL — INTERNAL RAILWAY CONSOLIDATED BILL from the
        hospital-PDF extraction + approved corrections + approved
        merges + validated totals + approved custom/local code
        decisions. No portal paste is read or required.
        """
        import base64

        if scheme != "railway":
            self._send_json({
                "error": "the internal consolidated bill is Railway-only"
            }, 400)
            return
        from .pdfgen import (FINAL_RAILWAY_LABEL,
                             build_final_railway_pdf)
        from .railway_workflow import (consolidate,
                                       validate_final_railway)
        from .settings import load_letterhead

        try:
            claim = self.ctx.store.load(scheme, claim_id)
        except ClaimCipherError as exc:
            self._send_json({"error": str(exc)}, 500)
            return
        except (ValueError, FileNotFoundError) as exc:
            self._send_json({"error": str(exc)}, 404)
            return

        try:
            payload = claim.to_dict()
            consolidated = consolidate(payload)
            validation = validate_final_railway(payload, consolidated)
            if validation["blocking"]:
                self._send_json({
                    "generated": False,
                    "error": (f"Final Railway bill blocked — "
                              f"{len(validation['blocking'])} blocking "
                              "reason(s)"),
                    "blocking": validation["blocking"],
                    "notices": validation["notices"],
                    "warnings": validation["warnings"],
                }, 409)
                return
            data, pages = build_final_railway_pdf(
                payload, consolidated, validation,
                margins=load_letterhead())
            self._send_json({
                "generated": True,
                "label": FINAL_RAILWAY_LABEL,
                "official_format": False,
                "pdf_base64": base64.b64encode(data).decode("ascii"),
                "filename": (f"railway_{claim_id}_"
                             "internal_consolidated_bill.pdf"),
                "pages": pages,
                "totals": consolidated["totals"],
                "counts": consolidated["counts"],
                "notices": validation["notices"],
                "warnings": validation["warnings"],
                "blocking": [],
            })
        except Exception as exc:
            self._send_json(
                {"error": f"final Railway bill failed: {exc}"}, 500)

    # ------------------------------------------------------------------
    # Phase 9.6 — Standard Government Bill, patient corrections, profiles
    # ------------------------------------------------------------------
    def _load_claim_or_404(self, scheme: str, claim_id: str):
        try:
            return self.ctx.store.load(scheme, claim_id)
        except ClaimCipherError as exc:
            self._send_json({"error": str(exc)}, 500)
            return None
        except (ValueError, FileNotFoundError) as exc:
            self._send_json({"error": str(exc)}, 404)
            return None

    def _handle_standard_bill_json(self, scheme: str,
                                   claim_id: str) -> None:
        """GET /api/claims/<scheme>/<id>/standard-bill — Sections A–E."""
        claim = self._load_claim_or_404(scheme, claim_id)
        if claim is None:
            return
        from .standard_bill import build_standard_bill
        try:
            bill = build_standard_bill(claim.to_dict())
        except Exception as exc:
            self._send_json({"error": f"standard bill failed: {exc}"}, 500)
            return
        self._send_json({"bill": bill})

    def _handle_standard_bill_pdf(self, scheme: str,
                                  claim_id: str) -> None:
        """GET /api/claims/<scheme>/<id>/pdf/standard — rendered PDF
        (letterhead margins applied; two passes for Page X of Y)."""
        import base64
        claim = self._load_claim_or_404(scheme, claim_id)
        if claim is None:
            return
        from .pdfgen import build_standard_bill_pdf
        from .settings import load_letterhead
        from .standard_bill import build_standard_bill
        try:
            bill = build_standard_bill(claim.to_dict())
            data, pages = build_standard_bill_pdf(
                bill, margins=load_letterhead())
        except Exception as exc:
            self._send_json(
                {"error": f"standard bill PDF failed: {exc}"}, 500)
            return
        self._send_json({
            "generated": True,
            "label": bill["label"],
            "official_format": False,
            "pdf_base64": base64.b64encode(data).decode("ascii"),
            "filename": f"standard_bill_{claim_id}.pdf",
            "pages": pages,
            "warnings": bill["warnings"],
        })

    def _handle_patient_correction(self, scheme: str,
                                   claim_id: str) -> None:
        """POST /api/claims/<scheme>/<id>/corrections/patient

        Body: {field, value, reason, user}. Field must be one of the 11
        primary fields. The extraction snapshot is never overwritten —
        the record keeps original + corrected + reason + timestamp +
        source evidence, and is reversible via .../corrections/undo.
        """
        try:
            payload = self._read_body_json()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        claim = self._load_claim_or_404(scheme, claim_id)
        if claim is None:
            return
        from .extraction.schema import PRIMARY_FIELDS
        from .standard_bill import (_FIELD_ALIASES,
                                    primary_fields_for_claim)
        raw_field = str(payload.get("field") or "")
        canonical = _FIELD_ALIASES.get(raw_field, raw_field)
        if canonical not in PRIMARY_FIELDS:
            self._send_json({
                "error": "field must be one of the 11 primary patient/"
                         "bill fields"
            }, 400)
            return
        value = payload.get("value")
        if not isinstance(value, str) or not value.strip():
            self._send_json({"error": "value is required"}, 400)
            return
        reason = str(payload.get("reason") or "").strip()
        if not reason:
            self._send_json({"error": "reason is required"}, 400)
            return
        user = str(payload.get("user") or "").strip() or "operator"

        effective = primary_fields_for_claim(claim.to_dict())
        before = effective.get(canonical) or {}
        extraction = claim.extraction or {}
        src = (extraction.get("primary") or {}).get(canonical) or {}
        from datetime import datetime, timezone
        entry = {
            "kind": "patient_field",
            "field": canonical,
            "original": before.get("value"),
            "original_raw": src.get("raw") or before.get("raw") or "",
            "value": value.strip(),
            "reason": reason,
            "user": user,
            "at": datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
            "evidence": {
                "page": src.get("page"),
                "raw": src.get("raw", ""),
                "confidence": src.get("confidence", ""),
                "method": src.get("method", ""),
            },
            "reversed": False,
        }
        corrections = list(claim.corrections or [])
        corrections.append(entry)
        claim.corrections = corrections
        claim.touch()
        try:
            self.ctx.store.save(claim)
        except Exception as exc:
            self._send_json({"error": f"save failed: {exc}"}, 500)
            return
        self._send_json({
            "created": True,
            "correction": entry,
            "effective": primary_fields_for_claim(claim.to_dict()),
        }, 201)

    def _handle_patient_correction_undo(self, scheme: str,
                                        claim_id: str) -> None:
        """POST /api/claims/<scheme>/<id>/corrections/undo

        Body: {field}. Marks the latest active correction for that field
        as reversed (history is kept — never deleted).
        """
        try:
            payload = self._read_body_json()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        claim = self._load_claim_or_404(scheme, claim_id)
        if claim is None:
            return
        from .extraction.schema import PRIMARY_FIELDS
        from .standard_bill import _FIELD_ALIASES
        raw_field = str(payload.get("field") or "")
        canonical = _FIELD_ALIASES.get(raw_field, raw_field)
        if canonical not in PRIMARY_FIELDS:
            self._send_json({"error": "unknown field"}, 400)
            return
        target = None
        for entry in reversed(list(claim.corrections or [])):
            if isinstance(entry, dict) and \
                    entry.get("field") == canonical and \
                    not entry.get("reversed"):
                target = entry
                break
        if target is None:
            self._send_json({
                "error": "no active correction to undo for this field"
            }, 404)
            return
        target["reversed"] = True
        from datetime import datetime, timezone
        target["reversed_at"] = datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        claim.touch()
        try:
            self.ctx.store.save(claim)
        except Exception as exc:
            self._send_json({"error": f"save failed: {exc}"}, 500)
            return
        from .standard_bill import primary_fields_for_claim
        self._send_json({
            "undone": True,
            "correction": target,
            "effective": primary_fields_for_claim(claim.to_dict()),
        })

    def _handle_profile_propose(self) -> None:
        """POST /api/formats/profiles/propose — create a PENDING
        hospital-format profile (never auto-approved)."""
        try:
            payload = self._read_body_json()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        from .extraction.profiles import ProfileError, propose_profile
        try:
            rec = propose_profile(
                hospital=str(payload.get("hospital") or ""),
                signature=str(payload.get("signature") or ""),
                field_aliases=payload.get("field_aliases"),
                column_maps=payload.get("column_maps"),
                notes=str(payload.get("notes") or ""),
                source_notes=str(payload.get("source_notes") or ""),
            )
        except ProfileError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        self._send_json({"created": True, "profile": rec}, 201)

    def _handle_profile_approve(self) -> None:
        """POST /api/formats/profiles/approve — explicit approval makes
        a pending profile reusable for future bills."""
        try:
            payload = self._read_body_json()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        from .extraction.profiles import ProfileError, approve_profile
        try:
            rec = approve_profile(str(payload.get("id") or ""))
        except ProfileError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        self._send_json({"approved": True, "profile": rec})

    def _handle_profile_reject(self) -> None:
        """POST /api/formats/profiles/reject — reject a pending profile."""
        try:
            payload = self._read_body_json()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        from .extraction.profiles import ProfileError, reject_profile
        try:
            rec = reject_profile(str(payload.get("id") or ""),
                                 reason=str(payload.get("reason") or ""))
        except ProfileError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        self._send_json({"rejected": True, "profile": rec})


def make_handler(ctx: AppContext):
    return type("BoundHandler", (Handler,), {"ctx": ctx})


def create_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                  ctx: AppContext | None = None) -> ThreadingHTTPServer:
    """Create (but do not start) the server — used by tests and __main__."""
    ctx = ctx or AppContext()
    server = ThreadingHTTPServer((host, port), make_handler(ctx))
    server.ctx = ctx  # expose shared state (used by main() and diagnostics)
    return server


def _startup_message(server) -> str:
    """One-line banner showing the local URL the server actually bound."""
    host, port = server.server_address[:2]
    return f"GovClaim Studio — http://{host}:{port}/ (local only)"


def _open_browser(url: str) -> None:
    """Best-effort default-browser open for the packaged Windows EXE.

    Never fatal: headless or locked-down machines get a clear manual
    instruction instead of a crash (Phase 10 requirement: show a clear
    startup or error message).
    """
    import webbrowser
    try:
        if webbrowser.open(url):
            return
    except Exception:
        pass
    print(f"  Could not open a browser automatically — open {url} manually.")


def main() -> int:
    """Application entry point (also used by the Windows portable EXE).

    Binds DEFAULT_HOST (127.0.0.1) only — never the hospital network.
    Inside a frozen build: writes a PID file for STOP_GOVCLAIM_STUDIO.bat
    and opens the default browser (disable with GOVCLAIM_NO_BROWSER=1).
    """
    try:
        server = create_server()
    except OSError as exc:
        in_use = exc.errno in (errno.EADDRINUSE,
                               getattr(errno, "WSAEADDRINUSE", 10048))
        if in_use:
            print("ERROR: port already in use — GovClaim Studio may "
                  "already be running.")
            print("       Stop it with STOP_GOVCLAIM_STUDIO.bat, then "
                  "start again.")
        else:
            print(f"ERROR: could not start the local server: {exc}")
        return 1

    url = f"http://{server.server_address[0]}:{server.server_address[1]}/"
    print(_startup_message(server))
    print(f"  CGHS catalogue : {server.ctx.cghs_catalogue.status['count']} records "
          f"(base column pending confirmation)")
    print(f"  Railway rates  : {server.ctx.railway_catalogue.status['status']}")

    from .paths import is_frozen, pid_file_path
    pid_path = None
    if is_frozen():
        try:
            pid_path = pid_file_path()
            pid_path.parent.mkdir(parents=True, exist_ok=True)
            pid_path.write_text(str(os.getpid()), encoding="ascii")
        except OSError as exc:
            pid_path = None
            print(f"  Warning: could not write PID file ({exc}) — "
                  "STOP_GOVCLAIM_STUDIO.bat will fall back to the "
                  "image name.")
        if not os.environ.get("GOVCLAIM_NO_BROWSER"):
            _open_browser(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping")
    finally:
        server.server_close()
        if pid_path is not None:
            try:
                pid_path.unlink()
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
