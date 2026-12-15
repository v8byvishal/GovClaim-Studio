"""Phase 9.6 Section F — extraction strategy and local OCR fallback.

Text mode is authoritative: a document with a reliable text layer is never
sent to OCR. Scanned pages use the local engine only; when it is not
available the page is reported honestly as unavailable, never as passed.
No network/cloud OCR is involved anywhere (engine_status exposes only
local binaries).
"""
from __future__ import annotations

from app.extraction import ocr as ocr_mod
from app.extraction.config import default_config

LONG_TEXT = ("Name : RAMESH KUMAR   Age : 40   Sex : M   Ward : 301 "
             "IP No : 123456   Bill No : CC/2026/0001")


class _FakePage:
    def __init__(self, text, height=842.0):
        self._text = text
        self.height = height
    def extract_text(self):
        return self._text
    def extract_words(self, extra_attrs=None):
        return []


def _codes(warnings):
    return [getattr(w, "code", w if isinstance(w, str) else "")
            for w in warnings]


def test_text_mode_never_invokes_ocr():
    calls = []
    def counting_ocr(page, page_no):
        calls.append(page_no)
        return {"text": "OCR TEXT THAT SHOULD NOT APPEAR", "confidence": 99}
    pages = [_FakePage(LONG_TEXT)] * 3
    warnings = []
    out = ocr_mod.ensure_readable(pages, default_config(), warnings,
                                  ocr_fn=counting_ocr)
    assert out["pages_scanned"] == 3
    assert out["unreliable_pages"] == []
    assert out["ocr_attempted"] == [] and out["ocr_succeeded"] == []
    assert calls == []                          # OCR never touched
    assert warnings == []


def test_blank_scanned_page_uses_injected_local_ocr():
    calls = []
    def fake_ocr(page, page_no):
        calls.append(page_no)
        return {"text": "Name : OCR PATIENT   Bill No : OCR-1",
                "confidence": 88.5}
    pages = [_FakePage(""), _FakePage(LONG_TEXT)]
    warnings = []
    out = ocr_mod.ensure_readable(pages, default_config(), warnings,
                                  ocr_fn=fake_ocr)
    assert calls == [1]                         # only the blank page
    assert out["ocr_attempted"] == [1]
    assert out["ocr_succeeded"] == [1]
    assert out["pages_scanned"] == 2
    assert "OCR PATIENT" in out["texts"][1]     # keyed by page number
    assert "ocr_page_used" in _codes(warnings)


def test_missing_local_engine_reports_unavailable_not_passed():
    warnings = []
    out = ocr_mod.ensure_readable([_FakePage("")], default_config(),
                                  warnings)      # no ocr_fn -> local engine
    assert out["ocr_attempted"] == []           # attempt rolled back
    assert out["ocr_succeeded"] == []
    assert out["ocr_available"] is False
    assert out["ocr_engine"] is None
    assert "ocr_unavailable" in _codes(warnings)
    msg = [w.message for w in warnings
           if getattr(w, "code", "") == "ocr_unavailable"][0]
    assert "no reliable selectable text" in msg
    assert "never fabricated" in msg


def test_disabled_engine_still_flags_blank_pages():
    cfg = default_config()
    cfg.ocr.enabled = False
    warnings = []
    out = ocr_mod.ensure_readable([_FakePage("")], cfg, warnings)
    assert out["ocr_attempted"] == []
    assert "ocr_disabled" in _codes(warnings)
    msg = [w.message for w in warnings
           if getattr(w, "code", "") == "ocr_disabled"][0]
    assert "manual review" in msg


def test_engine_status_exposes_local_only():
    status = ocr_mod.engine_status()
    assert set(status) == {"available", "engine", "binding_installed",
                           "reason"}
    assert status["engine"] in (None, "tesseract")
    assert "no cloud OCR" in status["reason"]
    blob = str(status).lower()
    for token in ("google", "azure", "aws", "openai", "http://", "https://"):
        assert token not in blob


def test_ocr_page_raises_when_local_engine_missing():
    if ocr_mod.engine_status()["available"]:
        # a local engine exists here — ocr_page must simply return a dict
        result = ocr_mod.ocr_page(_FakePage(""), 1, default_config())
        assert isinstance(result, dict) and "text" in result
        return
    try:
        ocr_mod.ocr_page(_FakePage(""), 1, default_config())
    except ocr_mod.OCRUnavailable as exc:
        assert "no cloud OCR" in str(exc) or "not available" in str(exc)
    else:
        raise AssertionError("OCRUnavailable must be raised without engine")


def test_attempted_pages_only_from_unreliable_scan():
    def counting_ocr(page, page_no):
        return {"text": "x", "confidence": 50}
    pages = [_FakePage(LONG_TEXT), _FakePage("tiny"), _FakePage("")]
    out = ocr_mod.ensure_readable(pages, default_config(), [],
                                  ocr_fn=counting_ocr)
    assert out["unreliable_pages"] == [2, 3]
    assert out["ocr_attempted"] == [2, 3]
    assert out["text_threshold"] == default_config().ocr.min_chars_per_page
