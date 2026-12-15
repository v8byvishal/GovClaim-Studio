"""Phase 9.6 — offline OCR fallback (Section J.3).

Layered strategy step 5: OCR runs ONLY on pages whose selectable text is
missing or unreliable — pages with reliable text are never OCR'd (a test
asserts the call pattern). No network/cloud OCR is used or permitted;
the only supported engine is local Tesseract.

When the engine (or its Python binding) is unavailable, extraction does
NOT fail: the page is reported as ``ocr_unavailable``, fields from that
page stay blank/low-confidence with an explicit warning, and nothing is
fabricated. Windows packaging notes for Phase 10 live in
``OCR_WINDOWS_NOTES`` below and in PHASE_9_6_REPORT.md.
"""
from __future__ import annotations

import re
from typing import Callable, Optional

from .config import ExtractionConfig, default_config
from .models import ExtractedWarning

__all__ = [
    "OCRUnavailable", "engine_status", "page_char_count",
    "scan_text_layer", "ensure_readable", "ocr_page",
    "OCR_WINDOWS_NOTES",
]

OCR_WINDOWS_NOTES = (
    "Phase 10 Windows packaging: optional OCR dependency = Tesseract OCR "
    "x64 (install to C:\\\\Program Files\\\\Tesseract-OCR, add to PATH) + "
    "pytesseract + Pillow. Wheels: pip install pytesseract pillow. "
    "Without them the app still runs; scanned pages are flagged "
    "'ocr_unavailable' for manual review. No cloud OCR endpoints."
)


class OCRUnavailable(RuntimeError):
    """Local OCR engine missing or failed — never a fatal extraction error."""


def engine_status() -> dict:
    """Availability of the LOCAL OCR engine (no network calls)."""
    try:
        import pytesseract  # noqa: F401
        have_binding = True
    except Exception:
        have_binding = False
    have_binary = False
    if have_binding:
        try:
            import pytesseract
            pytesseract.get_tesseract_version()
            have_binary = True
        except Exception:
            have_binary = False
    available = bool(have_binding and have_binary)
    return {
        "available": available,
        "engine": "tesseract" if available else None,
        "binding_installed": have_binding,
        "reason": "" if available else
        "local tesseract engine not available — scanned pages will be "
        "flagged for manual review (no cloud OCR is used)",
    }


def page_char_count(page) -> int:
    """Non-whitespace selectable-text characters on a page."""
    try:
        text = page.extract_text() or ""
    except Exception:
        return 0
    return len(re.sub(r"\s+", "", text))


def scan_text_layer(pages, cfg: Optional[ExtractionConfig] = None) -> dict:
    """Per-page text reliability (never invokes OCR)."""
    cfg = cfg or default_config()
    threshold = cfg.ocr.min_chars_per_page
    rows = []
    for i, page in enumerate(pages, start=1):
        chars = page_char_count(page)
        rows.append({"page": i, "chars": chars,
                     "reliable": chars >= threshold})
    return {
        "pages": rows,
        "unreliable": [r["page"] for r in rows if not r["reliable"]],
        "threshold": threshold,
    }


def ocr_page(page, page_no: int,
             cfg: Optional[ExtractionConfig] = None) -> dict:
    """OCR one unreliable page with the local engine.

    Raises OCRUnavailable when the engine/binding is missing. Returned
    dict carries text + mean confidence (0–100) from image words.
    """
    cfg = cfg or default_config()
    status = engine_status()
    if not status["available"]:
        raise OCRUnavailable(status["reason"])
    try:
        import pytesseract
        image = page.to_image(resolution=300)
        pil = image.original
        data = pytesseract.image_to_data(
            pil, lang=cfg.ocr.language,
            output_type=pytesseract.Output.DICT)
    except OCRUnavailable:
        raise
    except Exception as exc:  # engine present but render/OCR failed
        raise OCRUnavailable(f"OCR failed on page {page_no}: {exc}") from exc

    words, confs = [], []
    for text, conf in zip(data.get("text", []), data.get("conf", [])):
        try:
            c = float(conf)
        except (TypeError, ValueError):
            continue
        if text and text.strip() and c >= 0:
            words.append(text.strip())
            confs.append(c)
    mean_conf = round(sum(confs) / len(confs), 1) if confs else 0.0
    return {"page": page_no, "text": " ".join(words),
            "confidence": mean_conf,
            "method": "ocr"}


def ensure_readable(pages, cfg: Optional[ExtractionConfig] = None,
                    warnings: Optional[list] = None,
                    ocr_fn: Optional[Callable] = None) -> dict:
    """Run the layered text strategy: scan every page, OCR only the
    unreliable ones. `ocr_fn` exists for deterministic tests (defaults
    to the local Tesseract path).

    Returns stats attached to the extraction result:
    {pages_scanned, unreliable_pages, ocr_attempted, ocr_succeeded,
     ocr_engine, ocr_available}.
    """
    cfg = cfg or default_config()
    warnings = warnings if warnings is not None else []
    scan = scan_text_layer(pages, cfg)
    status = engine_status()
    attempted, succeeded = [], []
    texts: dict = {}
    engine = ocr_fn if ocr_fn is not None else (
        (lambda p, n: ocr_page(p, n, cfg)) if cfg.ocr.enabled else None)

    for page_no in scan["unreliable"]:
        if engine is None:
            break
        attempted.append(page_no)
        try:
            page = pages[page_no - 1]
            result = engine(page, page_no)
            succeeded.append(page_no)
            if isinstance(result, dict) and result.get("text"):
                texts[page_no] = result["text"]
            warnings.append(ExtractedWarning(
                code="ocr_page_used",
                message=(f"Page {page_no} had no reliable selectable text — "
                         f"offline OCR used (confidence "
                         f"{result.get('confidence')}). Confirm fields "
                         "against the source image."),
                page=page_no, severity="info",
                details={"confidence": result.get("confidence"),
                         "method": "ocr"}))
        except OCRUnavailable as exc:
            attempted.remove(page_no)
            warnings.append(ExtractedWarning(
                code="ocr_unavailable",
                message=(f"Page {page_no} has no reliable selectable text "
                         f"and local OCR is unavailable: {exc}. Fields from "
                         "this page stay blank for manual review — never "
                         "fabricated."),
                page=page_no, severity="warning",
                details={"page": page_no}))
        except Exception as exc:  # pragma: no cover - defensive
            attempted.remove(page_no)
            warnings.append(ExtractedWarning(
                code="ocr_failed",
                message=f"Offline OCR failed on page {page_no}: {exc}",
                page=page_no, severity="warning"))

    if scan["unreliable"] and engine is None:
        warnings.append(ExtractedWarning(
            code="ocr_disabled",
            message=("Scanned/unreliable text pages detected but OCR is "
                     "disabled in configuration — manual review required."),
            page=scan["unreliable"][0], severity="warning"))

    return {
        "pages_scanned": len(scan["pages"]),
        "unreliable_pages": scan["unreliable"],
        "ocr_attempted": attempted,
        "ocr_succeeded": succeeded,
        "ocr_engine": status["engine"],
        "ocr_available": status["available"],
        "text_threshold": scan["threshold"],
        "texts": texts,
    }
