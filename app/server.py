"""Local HTTP server for GovClaim Studio (localhost only).

Binds 127.0.0.1 by default — a single-computer application that must not
be exposed on the hospital network. Saved claims are encrypted at rest
(AES-256-GCM, see app.crypto); uploaded PDFs are extracted in memory and
never written to disk.

Serves the Phase 1 UI (a working copy of the audited starter) and a small
JSON API used by the interface:

    GET  /api/health                service status (public configuration)
    GET  /api/catalogue/cghs        CGHS master catalogue metadata (2594 records)
    GET  /api/catalogue/railway     Railway catalogue status (pending)
    GET  /api/auth/session          current Owner/Admin session status
    POST /api/auth/login            Owner/Admin passphrase → session cookie + CSRF
    POST /api/auth/logout           end the Owner/Admin session
    GET  /api/claims?scheme=X       list saved claims (authenticated owner only)
    POST /api/claims                save a claim draft (authenticated + CSRF)
    POST /api/extract               Phase 2: extract an uploaded hospital PDF
    POST /api/extract/review        Phase 3: evidenced PDF review (no load)
    POST /api/extraction/confirm    Phase 3: explicit reviewer confirmation gate

All saved-claim routes and all state-changing routes require a valid,
unexpired Owner/Admin session cookie and (for POST) a matching X-GCS-CSRF
token. No cloud or external services — a local desktop workflow.
Run:  python -m app.server
"""
from __future__ import annotations

import errno
import json
import logging
import os
import re
import threading
import time
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from pdfplumber.utils.exceptions import PdfminerException as pdf_errors

from .auth import (ABSOLUTE_TTL_SECONDS, CSRF_HEADER, IDLE_TTL_SECONDS,
                   ROLE_OWNER, SESSION_COOKIE, OwnerAuth)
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

    def __init__(self, railway_catalogue_path=None, auth: OwnerAuth | None = None):
        self.store = ClaimStore()
        self.auth = auth or OwnerAuth()
        self.cghs_catalogue = CGHSRateCatalogue.load()
        # Phase 7: the Railway store loads the user's own imported file
        # when one exists (env override for isolated tests); otherwise it
        # stays honestly pending — CGHS data is never substituted.
        path = (railway_catalogue_path
                or os.environ.get("GOVCLAIM_RAILWAY_CATALOGUE_PATH")
                or str(RAILWAY_CATALOGUE_JSON))
        self.railway_catalogue = RailwayRateCatalogue.load_installed(
            Path(path))
        # Phase 3: per-scheme reviewer workspace state (in-memory only).
        # Only /api/extraction/confirm may populate it after explicit review.
        self.workspace = {"cghs": {}, "railway": {}}
        # Graceful shutdown signal used by POST /api/app/exit (owner + CSRF).
        self.shutdown_event = threading.Event()


def _money_or_none(value):
    if value is None or value == "" or value == "—":
        return None
    if isinstance(value, (int, float)):
        raise InvalidOperation(f"money must be a printed string, got {value!r}")
    return parse_money(str(value))


def validate_extraction_quantities(extraction: dict, scheme: str) -> None:
    """Reject a claim save if any payable procedure line has no explicit
    valid quantity > 0. Zero, negative, empty and non-numeric quantities
    never reach claim totals or generated PDFs."""
    if scheme != "cghs" or not isinstance(extraction, dict):
        return
    from .qty import QuantityValidationError, parse_payable_qty
    from .rates import classify_item
    for dept in extraction.get("departments") or []:
        for item in (dept.get("items") or []):
            if classify_item(item)["category"] != "Procedure":
                continue
            try:
                parse_payable_qty(item.get("qty"))
            except QuantityValidationError as exc:
                label = item.get("sl_no") or \
                    item.get("service_code") or \
                    item.get("item_name") or "unknown line"
                raise ValueError(
                    f"Procedure line SL {label}: {exc}") from exc


def build_claim(payload: dict, catalogue=None) -> ClaimDocument:
    """Build a scheme-correct claim document from a UI payload.

    Raises ValueError on unknown scheme, bad money, bad procedure quantity,
    or a scheme/class mismatch. Money and quantity strings are parsed
    strictly — malformed values are rejected, never guessed.
    """
    scheme = payload.get("scheme")
    if scheme not in ("cghs", "railway"):
        raise ValueError(f"unknown scheme: {scheme!r}")
    claim = new_claim(scheme)
    if scheme == "railway" and (payload.get("code_rows")
                                or payload.get("rate_mappings")):
        raise ValueError(
            "Railway catalogue pending — calculations are disabled; "
            "CGHS codes, rates and portal rows are never used for Railway")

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
    claim.patient = PatientAdmissionDetails(
        **{k: str(v) for k, v in patient.items() if k in allowed_patient}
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
    if raw_portal:
        if not isinstance(raw_portal, str):
            raise ValueError("portal_raw must be a string")
        if scheme == "railway":
            # Phase 7: no Railway portal sample exists — raw capture only.
            # The CGHS parser must NEVER run on Railway text; field
            # mappings stay awaiting_sample instead of being invented.
            claim.portal_paste = PortalClaimPaste(
                scheme="railway", raw_text=raw_portal,
                parse_status="awaiting_sample",
                mapping_status="awaiting_sample",
            )
        else:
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
        validate_extraction_quantities(extraction, scheme)
        # Preserve the Phase 2 workspace's explicit code+qty rows, manual
        # annexure items and reconciliation inside the encrypted claim so
        # reopen / undo / PDF reproduce the exact reviewed bill.
        bill_keys = ("code_rows", "manual_items", "reconciliation")
        if any(k in payload for k in bill_keys):
            extraction = dict(extraction)
            extraction["bill_payload"] = {
                k: payload[k] for k in bill_keys if k in payload}
        claim.extraction = extraction
    corrections = payload.get("corrections")
    if corrections is not None:
        if not isinstance(corrections, list):
            raise ValueError("corrections must be a list")
        claim.corrections = [c for c in corrections if isinstance(c, dict)]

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

    # Phase 3: flag portal-vs-hospital mismatches (both sources preserved).
    from .portal import detect_conflicts
    claim.source_conflicts = detect_conflicts(claim)

    claim.rate_catalogue_status = (
        "imported_base_column_pending" if scheme == "cghs" else "pending_catalogue"
    )
    return claim


# Absolute filesystem paths (POSIX or Windows) must never appear in API
# error bodies — they disclose the local user's directory layout.
_PATH_IN_ERROR = re.compile(
    r"(?:[A-Za-z]:\\|\/)(?:[^\s'\":\\]+\/)*[^\s'\":\\]+\.(?:json|pdf|py|html|txt|xlsx)",
    re.IGNORECASE,
)


def _safe_error(exc: BaseException) -> str:
    """Sanitize an exception message for client-facing error responses."""
    text = str(exc) or exc.__class__.__name__
    return _PATH_IN_ERROR.sub("<redacted>", text)


class Handler(BaseHTTPRequestHandler):
    ctx: AppContext = None  # set by make_handler
    server_version = "GovClaimStudio/0.1-phase1"

    # -- helpers ----------------------------------------------------------
    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")

    def _send_json(self, obj, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_file_bytes(self, body: bytes, content_type: str,
                         filename: str = "") -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if filename:
            self.send_header("Content-Disposition",
                             f'inline; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _cookie(self, sid: str, *, max_age: int) -> None:
        """HttpOnly SameSite=Strict session cookie (loopback HTTP, no Secure)."""
        self.send_header(
            "Set-Cookie",
            f"{SESSION_COOKIE}={sid}; HttpOnly; SameSite=Strict; "
            f"Path=/; Max-Age={max_age}",
        )

    def _drain_request_body(self, limit: int = 5_000_000) -> None:
        """Consume any unread request body before sending an early 401/403.

        On Windows, closing a socket while unread request bytes remain can
        trigger TCP RST (WSAECONNABORTED / WinError 10053) in the client, so
        even a valid JSON error response never reaches the caller. Draining a
        bounded prefix before authorization keeps error responses readable.
        """
        try:
            remaining = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return
        if remaining <= 0:
            return
        remaining = min(remaining, limit)
        previous_timeout = self.connection.gettimeout()
        try:
            self.connection.settimeout(2.0)
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 65536))
                if not chunk:
                    return
                remaining -= len(chunk)
        except (OSError, TimeoutError):
            return
        finally:
            try:
                self.connection.settimeout(previous_timeout)
            except OSError:
                pass

    def _authorize(self, method: str, route: str) -> dict | None:
        """Enforce Owner/Admin authentication and CSRF; send 401/403 on failure.

        Returns the live session dict when allowed, otherwise None (a response
        has already been sent).
        """
        auth = getattr(self.ctx, "auth", None)
        if auth is None:
            self._drain_request_body()
            self._send_json({"error": "owner authentication unavailable",
                             "auth_required": True}, 503)
            return None
        if route == "/api/auth/login":
            return None  # handled directly (public entry point)
        session = auth.authenticate(self.headers.get("Cookie"))
        if session is None:
            self._drain_request_body()
            self._send_json({"error": "owner session required",
                             "auth_required": True}, 401)
            return None
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            token = self.headers.get(CSRF_HEADER)
            if not auth.verify_csrf(session, token):
                self._drain_request_body()
                self._send_json({"error": "CSRF token required or invalid"}, 403)
                return None
        return session

    def _send_file(self, path: Path) -> None:
        if not path.is_file():
            self._send_json({"error": "not found"}, 404)
            return
        body = path.read_bytes()
        self._send_file_bytes(
            body,
            _CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream"),
        )

    def log_message(self, fmt, *args):  # quiet by default
        if os.environ.get("GOVCLAIM_ACCESS_LOG"):
            super().log_message(fmt, *args)

    # -- routes -----------------------------------------------------------
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/") or "/"

        # Public configuration / login endpoints never expose patient data.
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
        if route == "/api/auth/session":
            session = self.ctx.auth.authenticate(self.headers.get("Cookie"))
            if session is None:
                self._send_json({"authenticated": False, "role": None}, 200)
            else:
                self._send_json({"authenticated": True, "role": session["role"],
                                 "csrf_token": session["csrf"],
                                 "idle_ttl": IDLE_TTL_SECONDS,
                                 "absolute_ttl": ABSOLUTE_TTL_SECONDS}, 200)
            return
        if route not in ("/api/health", "/api/settings",
                         "/api/catalogue/cghs", "/api/catalogue/railway"):
            if self._authorize("GET", route) is None:
                return

        if route == "/api/health":
            self._send_json({
                "status": "ok",
                "phase": 2,
                "app": "GovClaim Studio",
                "cghs_catalogue": self.ctx.cghs_catalogue.status,
                "railway_catalogue": self.ctx.railway_catalogue.status,
            })
            return
        if route == "/api/settings":
            from .state_store import load_settings
            self._send_json(load_settings(), 200)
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
            q = (query.get("q") or [""])[0].strip().lower()
            flat = (query.get("format") or [""])[0] == "list"
            try:
                from .legacy_compat import legacy_list_entry
                from .state_store import list_revisions
                claims = self.ctx.store.list(scheme)
                if q:
                    def _matches(c):
                        fields = (
                            c.get("bill_number"),
                            (c.get("bill") or {}).get("bill_number"),
                            c.get("patient_name"),
                            (c.get("patient") or {}).get("patient_name"),
                            (c.get("patient") or {}).get("ip_number"),
                            c.get("id"), c.get("claim_id"),
                        )
                        return any(q in str(v or "").lower() for v in fields)
                    claims = [c for c in claims if _matches(c)]
                if flat:
                    # Root app.py GET /api/claims?q=... → flat list, latest
                    # revision per scheme+bill, newest first.
                    best: dict = {}
                    for c in claims:
                        cid = c.get("claim_id")
                        revs = list_revisions(scheme, cid) if cid else []
                        rev = revs[-1]["rev"] if revs else 1
                        entry = legacy_list_entry(c, rev)
                        try:
                            full = self.ctx.store.load(
                                scheme, c.get("claim_id")).to_dict()
                            entry = legacy_list_entry(full, rev)
                        except Exception:
                            pass
                        key = (entry["scheme"], entry["bill"])
                        if key not in best or rev >= best[key]["rev"]:
                            best[key] = entry
                    self._send_json(
                        sorted(best.values(),
                               key=lambda e: str(e.get("at") or ""),
                               reverse=True)[:50], 200)
                    return
                # Compatibility with the user's supplied app.py claim listing
                # (id/at/bill/name/ward/rev) alongside the secure fields.
                for c in claims:
                    cid = c.get("claim_id")
                    revs = list_revisions(scheme, cid) if cid else []
                    c["id"] = cid
                    c["at"] = c.get("updated_at")
                    c["bill"] = c.get("bill_number") or ""
                    c["name"] = c.get("patient_name") or ""
                    c["ip"] = ""
                    c["ward"] = c.get("ward_category") or ""
                    c["rev"] = revs[-1]["rev"] if revs else 1
                self._send_json({"claims": claims})
            except ValueError as exc:
                self._send_json({"error": _safe_error(exc)}, 400)
            return
        if route.startswith("/api/claims/"):
            parts = route.split("/")  # ['', 'api', 'claims', scheme, id]
            if len(parts) == 4:
                # Root app.py GET /api/claims/<id> — look up by claim ID
                # across both isolated encrypted stores.
                from .legacy_compat import legacy_claim_record
                from .state_store import list_revisions
                cid = parts[3]
                for s in ("cghs", "railway"):
                    try:
                        claim = self.ctx.store.load(s, cid)
                    except Exception:
                        continue
                    revs = list_revisions(s, cid)
                    rev = revs[-1]["rev"] if revs else 1
                    self._send_json(legacy_claim_record(claim.to_dict(), rev))
                    return
                self._send_json({}, 404)
                return
            if len(parts) == 5:
                try:
                    from .state_store import list_revisions
                    claim = self.ctx.store.load(parts[3], parts[4])
                    out = claim.to_dict()
                    revs = list_revisions(parts[3], parts[4])
                    out["rev"] = revs[-1]["rev"] if revs else 1
                    out["revisions"] = revs
                    self._send_json(out)
                except ClaimCipherError as exc:
                    self._send_json({"error": "internal error"}, 500)
                except (ValueError, FileNotFoundError) as exc:
                    self._send_json({"error": "claim not found"}, 404)
                return
            if len(parts) == 7 and parts[5] == "bill" and parts[6] == "pdf":
                from .billpdf import render_bill_pdf
                try:
                    claim = self.ctx.store.load(parts[3], parts[4])
                except (ValueError, FileNotFoundError) as exc:
                    self._send_json({"error": "claim not found"}, 404)
                    return
                except ClaimCipherError as exc:
                    self._send_json({"error": "internal error"}, 500)
                    return
                d = claim.to_dict()
                ext = d.get("extraction") or {}
                bp = ext.get("bill_payload") or {}
                payload = {
                    "scheme": d["scheme"],
                    "ward_category": d.get("ward_category"),
                    "code_rows": bp.get("code_rows") or [],
                    "manual_items": bp.get("manual_items") or [],
                    "reconciliation": bp.get("reconciliation") or [],
                    "corrections": d.get("corrections") or [],
                }
                from .bill import build_final_bill
                cat = (self.ctx.railway_catalogue if d["scheme"] == "railway"
                       else self.ctx.cghs_catalogue)
                bill = build_final_bill(payload, cat, self.ctx.railway_catalogue)
                patient = {
                    "bill_no": (d.get("bill") or {}).get("bill_number") or "",
                    "bill_date": (d.get("bill") or {}).get("bill_date_raw") or "",
                    "name": (d.get("patient") or {}).get("patient_name") or "",
                    "age": (d.get("patient") or {}).get("age_raw") or "",
                    "sex": (d.get("patient") or {}).get("sex") or "",
                    "doa": (d.get("patient") or {}).get("doa_raw") or "",
                    "dod": (d.get("patient") or {}).get("dod_raw") or "",
                    "bpl": (d.get("patient") or {}).get("billing_type") or "",
                    "ip_no": (d.get("patient") or {}).get("ip_number") or "",
                    "uhid": (d.get("patient") or {}).get("uhid") or "",
                    "doctor": (d.get("patient") or {}).get("doctor") or "",
                }
                from .state_store import load_settings
                try:
                    pdf = render_bill_pdf(bill, patient, load_settings())
                    self._send_file_bytes(pdf, "application/pdf",
                                          f"Final-Bill-{parts[4]}.pdf")
                except Exception as exc:
                    self._send_json({"error": "bill PDF failed"}, 500)
                return
            if len(parts) == 6 and parts[5] == "revisions":
                from .state_store import list_revisions
                self._send_json({"revisions": list_revisions(
                    parts[3], parts[4])}, 200)
                return
            if len(parts) == 7 and parts[5] == "revisions":
                from .state_store import list_revisions
                try:
                    rev = int(parts[6])
                except ValueError:
                    self._send_json({"error": "invalid revision"}, 400)
                    return
                entries = list_revisions(parts[3], parts[4],
                                         include_snapshots=True)
                match = next((e for e in entries if e.get("rev") == rev), None)
                if match is None:
                    self._send_json({"error": "revision not found"}, 404)
                    return
                self._send_json({
                    "rev": rev,
                    "at": match.get("at"),
                    "reason": match.get("reason"),
                    "snapshot": match.get("snapshot"),
                }, 200)
                return
            if (len(parts) == 7 and parts[5] == "pdf"
                    and parts[6] == "preview"):
                # Phase 8: Preview Draft PDF — always available, clearly
                # marked draft, may carry warnings.
                self._handle_claim_pdf(parts[3], parts[4], finalize=False)
                return
        self._send_json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/")

        if route == "/api/auth/login":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 4096:
                    raise ValueError("invalid login request")
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                passphrase = (body or {}).get("passphrase") if isinstance(body, dict) else None
                if not isinstance(passphrase, str):
                    raise ValueError("passphrase required")
                session = self.ctx.auth.login(passphrase)
                if session is None:
                    self._send_json({"error": "invalid owner passphrase",
                                     "auth_required": True}, 401)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                # Cookie lifetime covers the absolute session lifetime; the
                # server enforces both idle and absolute expiry, so an active
                # session is never cut off by cookie expiry before idle TTL.
                self._cookie(session["sid"], max_age=self.ctx.auth.absolute_ttl)
                self.send_header("Cache-Control", "no-store")
                self._security_headers()
                self.end_headers()
                self.wfile.write(json.dumps({
                    "authenticated": True,
                    "role": session["role"],
                    "csrf_token": session["csrf"],
                    "idle_ttl": self.ctx.auth.idle_ttl,
                    "absolute_ttl": self.ctx.auth.absolute_ttl,
                }).encode("utf-8"))
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self._send_json({"error": _safe_error(exc)}, 400)
            return

        session = self._authorize("POST", route)
        if session is None:
            return
        if route == "/api/app/exit":
            # Owner-authenticated, CSRF-protected graceful shutdown used by
            # the in-application "Exit GovClaim Studio" control.
            logging.info("owner requested graceful application shutdown")
            self.ctx.shutdown_event.set()
            self._send_json({"status": "shutting_down",
                             "message": "GovClaim Studio is closing."}, 200)
            return
        if route == "/api/auth/logout":
            self.ctx.auth.logout(session)
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self._cookie("", max_age=0)
            self.send_header("Cache-Control", "no-store")
            self._security_headers()
            self.end_headers()
            self.wfile.write(b'{"authenticated": false}')
            return

        if route == "/api/settings":
            from .state_store import save_settings
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 100_000:
                    raise ValueError("missing or oversized settings body")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                self._send_json(save_settings(payload), 200)
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self._send_json({"error": _safe_error(exc)}, 400)
            return
        if route == "/api/rates/quote":
            self._handle_rates_quote()
            return
        if route == "/api/bill/preview":
            self._handle_bill_preview(as_pdf=False)
            return
        if route == "/api/bill/pdf":
            self._handle_bill_preview(as_pdf=True)
            return
        if route == "/api/extract":
            self._handle_extract()
            return
        if route == "/api/extract/review":
            self._handle_extract_review()
            return
        if route == "/api/extraction/confirm":
            self._handle_extraction_confirm()
            return
        if route == "/api/portal/parse":
            self._handle_portal_parse()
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
        if route == "/api/claims":
            self._handle_claim_save()
            return
        if route.startswith("/api/claims/"):
            parts = route.split("/")  # ['', 'api', 'claims', scheme, id, …]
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

    def _unsupported_or_unauthorized(self, method: str) -> None:
        """Never emit Python's default HTML error page for mutating methods."""
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/")
        session = self._authorize(method, route)
        if session is None:
            return
        self._send_json({"error": "method not allowed"}, 405)

    def do_DELETE(self) -> None:
        self._unsupported_or_unauthorized("DELETE")

    def do_PUT(self) -> None:
        self._unsupported_or_unauthorized("PUT")

    def do_PATCH(self) -> None:
        self._unsupported_or_unauthorized("PATCH")

    def _handle_claim_save(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 5_000_000:
                raise ValueError("missing or oversized body")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("body must be a JSON object")
            from .legacy_compat import is_legacy_payload, normalize_legacy_payload
            from .state_store import append_revision, list_revisions
            if is_legacy_payload(payload):
                payload = normalize_legacy_payload(payload)
            _scheme = payload.get("scheme")
            _cat = (self.ctx.railway_catalogue if _scheme == "railway"
                    else self.ctx.cghs_catalogue)
            prior = None
            req_id = payload.get("claim_id")
            if isinstance(req_id, str) and req_id:
                try:
                    prior = self.ctx.store.load(_scheme, req_id)
                except Exception:
                    prior = None
            claim = build_claim(payload, catalogue=_cat)
            if prior is not None:
                claim.claim_id = prior.claim_id
                claim.created_at = prior.created_at
            # Phase 7: a save that OMITS these keys must not wipe decisions
            # or mappings already recorded on the stored claim (the UI
            # resends them when loaded; API clients may not). Same-scheme
            # claims only — a claim id from another scheme never loads.
            if prior is not None:
                if "duplicate_decisions" not in payload:
                    claim.duplicate_decisions = prior.duplicate_decisions
                if "rate_mappings" not in payload:
                    claim.rate_mappings = prior.rate_mappings
            path = self.ctx.store.save(claim)
            rev = append_revision(
                claim.scheme, claim.claim_id,
                snapshot=prior.to_dict() if prior is not None else None,
                reason=payload.get("revision_reason") or
                       ("Saved bill update" if prior is not None
                        else "Initial save"))
            self._send_json({
                "saved": True,
                "claim_id": claim.claim_id,
                "scheme": claim.scheme,
                "status": claim.status,
                "file": str(path.name),
                "source_conflicts": claim.source_conflicts,
                "rev": rev,
                "revisions": list_revisions(claim.scheme, claim.claim_id),
            }, 201)
        except (ValueError, InvalidOperation, RateCatalogueError, json.JSONDecodeError) as exc:
            self._send_json({"saved": False, "error": _safe_error(exc)}, 400)
        except Exception as exc:  # honest failure, never a fake success
            self._send_json({"saved": False, "error": "save failed"}, 500)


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
            self._send_json({"error": "internal error"}, 500)
            return
        except (ValueError, FileNotFoundError) as exc:
            self._send_json({"error": "claim not found"}, 404)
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
            data, pages = build_claim_pdf(payload, prepared, mode=mode)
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
            self._send_json({"error": "PDF generation failed"}, 500)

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
            self._send_json({"error": _safe_error(exc)}, 400)
        except Exception as exc:  # honest failure, never a fake success
            self._send_json({"error": "parse failed"}, 500)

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
            self._send_json({"error": _safe_error(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": "analysis failed"}, 500)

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
            self._send_json({"error": "claim not found"}, 404)
        except ClaimCipherError as exc:
            self._send_json({"error": "internal error"}, 500)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"error": _safe_error(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": "duplicate action failed"}, 500)

    # ------------------------------------------------------------------
    # Phase 5 — CGHS rate matching (procedure-only ward calculation)
    # ------------------------------------------------------------------
    def _handle_bill_preview(self, as_pdf: bool) -> None:
        """POST /api/bill/preview → canonical Final Bill JSON;
        POST /api/bill/pdf → compact Final Bill PDF bytes.

        Both use the exact same ``app.bill.build_final_bill`` Decimal engine
        and strict quantity validation. Never computes rates in the browser.
        """
        import json as _json
        from .bill import build_final_bill
        from .billpdf import render_bill_pdf
        from .state_store import load_settings
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 5_000_000:
                raise ValueError("missing or oversized body")
            payload = _json.loads(self.rfile.read(length).decode("utf-8"))
            bill = build_final_bill(
                payload, self.ctx.cghs_catalogue, self.ctx.railway_catalogue)
            if as_pdf:
                try:
                    pdf = render_bill_pdf(
                        bill, payload.get("patient") or {}, load_settings())
                except Exception as exc:
                    self._send_json({"error": "PDF failed"}, 500)
                    return
                self._send_file_bytes(pdf, "application/pdf", "Final-Bill.pdf")
                return
            self._send_json(bill, 200)
        except (ValueError, TypeError, _json.JSONDecodeError) as exc:
            self._send_json({"error": _safe_error(exc), "status": "quantity_invalid"
                             if "quantity" in str(exc).lower() else "invalid"},
                            400)
        except Exception as exc:
            self._send_json({"error": "bill preview failed"}, 500)

    def _handle_rates_quote(self) -> None:
        """POST /api/rates/quote — one-line stateless rate lookup.

        Body: {"code": str, "qty": str|int|float, "ward": general|semi|private,
               "scheme": cghs|railway}. Returns the exact Decimal rate from
        the selected ward's master workbook and exact rate × validated qty.
        No arithmetic is performed in the browser. Railway is isolated:
        quoting without a verified Railway catalogue is refused (400).
        """
        from .qty import QuantityValidationError, parse_payable_qty
        from .rates import calculate_procedure_rate
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 100_000:
                raise ValueError("missing or oversized body")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("body must be a JSON object")
            scheme = body.get("scheme") or "cghs"
            if scheme not in ("cghs", "railway"):
                raise ValueError(f"unknown scheme: {scheme!r}")
            if scheme == "railway":
                self._send_json({
                    "error": ("Railway rate catalogue pending verification — "
                              "calculations are disabled; no CGHS fallback."),
                    "status": "pending_catalogue",
                }, 400)
                return
            qty = parse_payable_qty(body.get("qty"))
            code = str(body.get("code") or "").strip()
            ward = str(body.get("ward") or "semi").strip().lower()
            if ward not in ("general", "semi", "private"):
                raise ValueError(f"unknown ward: {ward!r}")
            if not code:
                raise ValueError("missing procedure code")
            try:
                rec = self.ctx.cghs_catalogue.get(code)
            except KeyError:
                self._send_json({
                    "status": "rate_unavailable", "code": code,
                    "ward": ward, "calculated_amount": None,
                    "note": ("approved CGHS code is not present in the "
                             "2,594-record master catalogue — no rate assigned"),
                }, 200)
                return
            quote = calculate_procedure_rate(
                rec, ward=ward, category="Procedure", qty=qty,
                approved_mapping=True,
                billed_amount=body.get("billed_amount"))
            quote["code"] = code
            quote["description"] = rec.description
            quote["qty"] = str(qty)
            self._send_json(quote, 200)
        except QuantityValidationError as exc:
            self._send_json({"error": _safe_error(exc), "status": "quantity_invalid",
                             "calculated_amount": None}, 400)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"error": _safe_error(exc), "status": "invalid"}, 400)
        except Exception as exc:
            self._send_json({"error": "rate quote failed"}, 500)

    def _handle_rates_match(self) -> None:
        """POST /api/rates/match — stateless classification + matching.

        Body: {"extraction": dict, "scheme": "cghs"|"railway" (default
        cghs), "ward": general|semi|private (default semi),
        "rate_mappings": [ ... ] (optional, from a saved claim)}.

        Never stores and never approves a mapping. CGHS responses compute
        procedure rates directly from the selected ward's master workbook
        rate (no multipliers); non-numeric master cells are flagged for
        manual review. Railway requests return its pending status (or match
        only the user-imported Railway catalogue) with zero CGHS data.
        """
        from .rates import WARD_RATE_COLUMNS, match_extraction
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
                if ward not in WARD_RATE_COLUMNS:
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
            if ward not in WARD_RATE_COLUMNS:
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
            self._send_json({"error": _safe_error(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": "rate match failed"}, 500)

    def _handle_claim_rates(self, scheme: str, claim_id: str) -> None:
        """POST /api/claims/<scheme>/<id>/rates — record a manual mapping
        decision (approve/reject/revise) with server-stamped history.

        Body: {"action": approve|reject, "item_ref": {dept_index,
        item_index}, "catalogue_code"?, "note"?, "via"?: "match"|
        "crosswalk"}. Default via="match" keeps the Phase 5 gate: the code
        must be among the deterministic match candidates. via="crosswalk"
        records an explicit workbench decision against ANY catalogue
        record and REQUIRES a non-empty reason — still a human action,
        never automatic. CGHS rates come directly from the ward master
        workbooks (no multipliers).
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
                    self._drain_request_body()
                    self._send_json({
                        "error": "Railway rate matching is pending its own "
                                 "catalogue — CGHS mappings do not apply",
                    }, 409)
                    return
                catalogue = self.ctx.railway_catalogue
            else:
                self._drain_request_body()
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
                # CGHS records keep the three ward master columns;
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
                "production_enabled": True,
                "rate_mappings": claim.rate_mappings,
                "item": target,
            }, 200)
        except FileNotFoundError as exc:
            self._send_json({"error": "claim not found"}, 404)
        except ClaimCipherError as exc:
            self._send_json({"error": "internal error"}, 500)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"error": _safe_error(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": "rate action failed"}, 500)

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
            self._send_json({"error": _safe_error(exc)}, 400)
        except Exception as exc:
            self._send_json(
                {"error": "railway catalogue import failed"}, 500)

    def _handle_railway_catalogue_export(self) -> None:
        """POST /api/catalogue/railway/export — export the validated,
        imported Railway records (original columns kept)."""
        from .railway_rates import export_records_csv
        try:
            if len(self.ctx.railway_catalogue) == 0:
                self._drain_request_body()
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
            self._send_json({"error": _safe_error(exc)}, 400)
        except Exception as exc:
            self._send_json(
                {"error": "railway catalogue export failed"}, 500)

    def _handle_crosswalk_search(self) -> None:
        """POST /api/crosswalk/search — stateless search across the
        2,594 CGHS master catalogue records (code / description / speciality).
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
            self._send_json({"error": _safe_error(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": "crosswalk search failed"}, 500)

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
                    "production_enabled": True,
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
                "production_enabled": True,
                "note": "imported rows are status=pending — explicit "
                        "approval still required in the workbench",
            }, 200)
        except FileNotFoundError as exc:
            self._send_json({"error": "claim not found"}, 404)
        except ClaimCipherError as exc:
            self._send_json({"error": "internal error"}, 500)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"error": _safe_error(exc)}, 400)
        except Exception as exc:
            self._send_json(
                {"error": "crosswalk import failed"}, 500)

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
                "production_enabled": True,
            }, 200)
        except FileNotFoundError as exc:
            self._send_json({"error": "claim not found"}, 404)
        except ClaimCipherError as exc:
            self._send_json({"error": "internal error"}, 500)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json({"error": _safe_error(exc)}, 400)
        except Exception as exc:
            self._send_json(
                {"error": "crosswalk export failed"}, 500)

    def _extract_from_payload(self, payload: dict):
        """Shared in-memory PDF extraction from a base64 upload payload.

        PDF bytes stay in memory; the original upload is never written to
        disk or altered. Returns (ExtractionResult, filename, scheme).
        """
        import base64
        import io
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
            if len(raw) < 1024 or b"%%EOF" not in raw[-2048:]:
                raise ValueError("PDF is truncated, unreadable or has no valid EOF marker")
        from .extraction import extract_bill
        result = extract_bill(io.BytesIO(raw), scheme=scheme, filename=filename)
        if result.to_dict()["source"]["pages"] < 1:
            raise ValueError("PDF has no readable pages")
        return result, filename, scheme

    def _read_extract_body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 7_000_000:
            # Drain a bounded portion of the oversized request body so the
            # client receives a clean HTTP 400 instead of a broken pipe.
            remaining = min(max(length, 0), 8_000_000)
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 65536))
                if not chunk:
                    break
                remaining -= len(chunk)
            raise ValueError("missing or oversized body (base64 PDF must be under 5 MB)")
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("body must be a JSON object")
        return payload

    def _handle_extract(self) -> None:
        """POST /api/extract — run Phase 2 extraction on an uploaded PDF.

        Body: {"filename": str, "data": base64 str, "scheme": "cghs"|"railway"}.
        The PDF bytes stay in memory (io.BytesIO) — uploaded patient PDFs are
        never written to disk; the response is the full evidenced
        ExtractionResult.
        """
        try:
            result, filename, _ = self._extract_from_payload(
                self._read_extract_body())
            out = result.to_dict()
            out["source"]["filename"] = filename
            self._send_json(out, 200)
        except (ValueError, json.JSONDecodeError, pdf_errors,
                OSError, EOFError) as exc:
            self._send_json({"error": _safe_error(exc)}, 400)
        except Exception as exc:  # honest failure, never a fake success
            self._send_json({"error": "extraction failed"}, 500)

    def _handle_extract_review(self) -> None:
        """POST /api/extract/review — evidenced Phase 3 review payload.

        Reuses ``/api/extract`` in-memory extraction, then adds Phase 3
        patient fields, section classification and conservative CGHS
        candidates. NEVER loads anything into the active bill.
        """
        from .extraction.review import build_review
        try:
            result, filename, scheme = self._extract_from_payload(
                self._read_extract_body())
            cat = (self.ctx.railway_catalogue if scheme == "railway"
                   else self.ctx.cghs_catalogue)
            review = build_review(result, cat, scheme)
            review["extraction"]["source"]["filename"] = filename
            review["source_file"] = filename
            self._send_json(review, 200)
        except (ValueError, json.JSONDecodeError, pdf_errors,
                OSError, EOFError) as exc:
            self._send_json({"error": _safe_error(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": "extraction review failed"}, 500)

    def _handle_extraction_confirm(self) -> None:
        """POST /api/extraction/confirm — explicit reviewer confirmation gate.

        Re-extracts from the SAME original PDF bytes (client cannot fabricate
        source values), verifies the SHA-256 matches the reviewed upload, and
        transfers only reviewer-approved rows exact selected-ward master rate ×
        explicitly entered quantity. Refuses unconfirmed requests.
        """
        from .extraction.review import build_review, confirm_review
        try:
            payload = self._read_extract_body()
            if not payload.get("confirmed"):
                raise ValueError(
                    "Extraction must be explicitly confirmed by the reviewer "
                    "before anything is loaded into the bill")
            result, _filename, scheme = self._extract_from_payload(payload)
            expected_sha = payload.get("source_sha256")
            if not isinstance(expected_sha, str) or not expected_sha.strip():
                raise ValueError(
                    "Missing source_sha256 — review must be bound to the exact "
                    "uploaded PDF before confirmation")
            if expected_sha != result.sha256:
                raise ValueError(
                    "Uploaded PDF SHA-256 changed since review — re-review required")
            cat = (self.ctx.railway_catalogue if scheme == "railway"
                   else self.ctx.cghs_catalogue)
            review = build_review(result, cat, scheme)
            if "corrections" in payload and isinstance(payload["corrections"], list):
                review["corrections"] = payload["corrections"]
            if "patient_corrections" in payload and isinstance(payload["patient_corrections"], list):
                review["patient_corrections"] = payload["patient_corrections"]
            out = confirm_review(
                review, payload.get("selections") or [],
                scheme=scheme,
                ward=str(payload.get("ward_category") or "semi"),
                catalogue=cat,
                confirmed=True)
            # Transfer ONLY after successful explicit confirmation. The
            # workspace dict is the reviewer's live in-memory session state
            # (never written from handlers; no unreviewed data is loaded).
            workspace = getattr(self.ctx, "workspace", None)
            if isinstance(workspace, dict):
                data = workspace.setdefault(scheme, {})
                bill = out["bill"]
                data["code_rows"] = out["code_rows"]
                data["manual_items"] = out["manual_items"]
                data["reconciliation"] = bill.get("reconciliation") or []
                data["corrections"] = out["corrections"]
                data["extraction"] = review["extraction"]
                data["extraction_review"] = review
                data["bill"] = bill
                data["last_transfer"] = {
                    "at": out["confirmation_at"],
                    "source_sha256": out["source_sha256"],
                    "code_row_count": len(out["code_rows"]),
                    "annexure_item_count": len(out["manual_items"]),
                    "unmapped_count": len(out["unmapped_items"]),
                }
            out["loaded_into_active_bill"] = True
            self._send_json(out, 200)
        except (ValueError, json.JSONDecodeError, pdf_errors,
                OSError, EOFError) as exc:
            self._send_json({"error": _safe_error(exc),
                             "confirmation_required": True}, 400)
        except Exception as exc:
            self._send_json({"error": "extraction confirmation failed"},
                            500)


def make_handler(ctx: AppContext):
    return type("BoundHandler", (Handler,), {"ctx": ctx})


def create_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                  ctx: AppContext | None = None,
                  auth: OwnerAuth | None = None) -> ThreadingHTTPServer:
    """Create (but do not start) the server — used by tests and __main__."""
    ctx = ctx or AppContext(auth=auth)
    server = ThreadingHTTPServer((host, port), make_handler(ctx))
    server.ctx = ctx  # expose shared state (used by main() and diagnostics)
    return server


def _startup_message(server) -> str:
    """One-line banner showing the local URL the server actually bound."""
    host, port = server.server_address[:2]
    return f"GovClaim Studio — http://{host}:{port}/ (local only)"


def _configure_frozen_logging() -> None:
    """Write startup/runtime diagnostics to %LOCALAPPDATA%\\GovClaimStudio\\logs.

    Development behaviour (console logging) is unchanged; only frozen
    Windows builds get an on-disk log file for support.
    """
    from .paths import is_frozen, user_data_dir
    if not is_frozen():
        return
    try:
        log_dir = user_data_dir() / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / "server.log"
        if path.is_file() and path.stat().st_size > 1_000_000:
            path.replace(log_dir / "server.log.old")
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        handler = logging.FileHandler(path, encoding="utf-8", errors="replace")
        handler.setFormatter(logging.Formatter(
            "%(asctime)s [server] %(levelname)s %(message)s"))
        root.addHandler(handler)
        logging.info("frozen server starting (pid=%s)", os.getpid())
    except Exception as exc:
        print(f"  Warning: could not initialise diagnostic log: {exc}")


def _wait_until_ready(server, timeout: float = 20.0) -> bool:
    """Poll the local health endpoint before announcing readiness."""
    host, port = server.server_address[:2]
    url = f"http://{host}:{port}/api/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        if server.ctx.shutdown_event.is_set():
            return False
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200 and json.loads(
                        resp.read().decode("utf-8", "replace")).get("status") == "ok":
                    return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def _open_browser(url: str) -> None:
    """Best-effort default-browser open AFTER the server is ready.

    Never fatal: headless or locked-down machines get a clear manual
    instruction instead of a crash.
    """
    import webbrowser
    try:
        if webbrowser.open(url):
            logging.info("default browser opened: %s", url)
            return
    except Exception as exc:
        logging.info("default browser open raised: %s", exc)
    logging.info("browser did not open automatically; URL is %s", url)
    print(f"  Could not open a browser automatically — open {url} manually.")


def main() -> int:
    """Application entry point (also used by the Windows portable EXE).

    Binds DEFAULT_HOST (127.0.0.1) only — never the hospital network.
    Inside a frozen build: writes a PID file for STOP_GOVCLAIM_STUDIO.bat,
    waits for /api/health readiness before opening the default browser,
    logs diagnostics to %LOCALAPPDATA%\\GovClaimStudio\\logs, and supports
    graceful shutdown via POST /api/app/exit (owner + CSRF).
    """
    _configure_frozen_logging()
    try:
        from .entry_guard import verify_entrypoint_boundary
        verify_entrypoint_boundary(DEFAULT_HOST)
        server = create_server()
    except (OSError, RuntimeError) as exc:
        logging.exception("startup failed")
        in_use = getattr(exc, "errno", None) in (
            errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", 10048))
        if in_use:
            print("ERROR: port already in use — GovClaim Studio may "
                  "already be running.")
            print("       Stop it with STOP_GOVCLAIM_STUDIO.bat, then "
                  "start again.")
        elif isinstance(exc, RuntimeError):
            print(f"ERROR: entrypoint boundary check failed: {exc}")
        else:
            print(f"ERROR: could not start the local server: {exc}")
        return 1

    url = f"http://{server.server_address[0]}:{server.server_address[1]}/"
    print(_startup_message(server))
    print(f"  CGHS catalogue : {server.ctx.cghs_catalogue.status['count']} records "
          f"(direct ward master rates from 3 workbooks, no multipliers)")
    print(f"  Railway rates  : {server.ctx.railway_catalogue.status['status']}")
    if server.ctx.auth.generated_passphrase:
        print(f"  OWNER passphrase (ephemeral, local console only): "
              f"{server.ctx.auth.generated_passphrase}")
    else:
        print("  OWNER passphrase : supplied via GOVCLAIM_OWNER_PASSPHRASE")

    from .paths import is_frozen, pid_file_path
    pid_path = None
    if is_frozen():
        try:
            pid_path = pid_file_path()
            pid_path.parent.mkdir(parents=True, exist_ok=True)
            pid_path.write_text(str(os.getpid()), encoding="ascii")
            logging.info("PID file written: %s", pid_path)
        except OSError as exc:
            pid_path = None
            print(f"  Warning: could not write PID file ({exc}) — "
                  "STOP_GOVCLAIM_STUDIO.bat will fall back to the "
                  "image name.")

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        if not _wait_until_ready(server):
            logging.error("server did not become ready")
            print("ERROR: server did not become ready — see diagnostic log.")
            return 1
        logging.info("server ready at %s", url)
        if is_frozen() and not os.environ.get("GOVCLAIM_NO_BROWSER"):
            _open_browser(url)
        # Wait for graceful shutdown request (or Ctrl+C in development).
        while not server.ctx.shutdown_event.is_set():
            time.sleep(0.25)
        logging.info("shutdown event received")
    except KeyboardInterrupt:
        print("\nstopping")
        logging.info("keyboard interrupt — stopping")
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        if pid_path is not None:
            try:
                pid_path.unlink()
            except OSError:
                pass
        logging.info("server stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
