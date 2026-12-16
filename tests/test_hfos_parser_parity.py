"""Parser parity with the canonical HFOS source
(``hfos_reference/Source_Code/CGHS_Billing_Suite_Pro.html``, the functions
``splitLine`` / ``normalizeCell`` / ``detectHeaderMap`` / ``looksLikeCode``
/ ``guessRowFromCells`` / ``parseBillText`` / ``generateOcrVariants`` /
``normalizeAdjFactor`` / ``computeRow``).

``_hfos_parse`` below is a line-by-line transcription of the HFOS
reference parser (kept readable, not imported from production code) so
these tests compare OUR parser against the real behaviour — including
the deliberate divergences recorded in PRODUCT_ALIGNMENT_REPORT.md §8:
  * non-code-like / S.No / separator lines: HFOS drops them, GovClaim
    retains them as ``unrecognized`` evidence (no silent row, no loss);
  * digit-only codes (HSN-style): HFOS skips, GovClaim retains (the
    ``_gate_pass`` superset) — still never priced without an approved
    source;
  * duplicate codes are BOTH retained and flagged (HFOS merges only at
    Load-Into-Bill time; we never merge silently).
All fixtures are SYNTHETIC — no real patient data anywhere.
"""
from __future__ import annotations

import re
from decimal import Decimal

from app.catalogue import CGHSRateCatalogue
from app.money import parse_money
from app.portal import parse_portal
from app.billsheet import (STATUS_INVALID_QTY, STATUS_MISMATCH, STATUS_OK,
                           compute_rows, generate_ocr_variants,
                           normalize_adj_factor)

# ---------------------------------------------------------------------------
# Faithful HFOS transcription (floats on purpose — HFOS uses Number math)
# ---------------------------------------------------------------------------
_INVIS = re.compile(r"[\u00A0\u200B]")


def _hfos_norm(cell) -> str:
    s = _INVIS.sub(" ", str(cell))
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _hfos_split_line(line: str):
    cells = line.split("\t")
    if len(cells) < 5:
        cells = re.split(r"\s{2,}", line)
    if len(cells) < 5:
        cells = re.split(r"\s*\|\s*", line)
    return [_hfos_norm(c) for c in cells]


def _hfos_key(cell: str) -> str:
    return re.sub(r"[.\-_]", "", cell.strip().lower())


def _hfos_header(cell: str, aliases) -> bool:
    c = cell.strip().lower()
    return any(c == a or a in c for a in aliases)


_HFOS_CODE = ("code", "item code", "procedure code", "cghs code", "sl code")
_HFOS_QTY = ("qty", "quantity", "quantity required", "nos", "number")
_HFOS_COST = ("procedure cost", "cost", "rate", "price", "amount rate",
              "unit rate")
_HFOS_TOTAL = ("total amount", "amount", "grand total", "total")
_HFOS_ADJ = ("adjustment factor", "adjust factor", "adj factor", "factor",
             "adj factor %")


def _hfos_detect(cells):
    code_idx = qty_idx = cost_idx = total_idx = adj_idx = -1
    for i, raw in enumerate(cells):
        v = str(raw).strip()
        if not v:
            continue
        k = _hfos_key(v)
        if code_idx < 0 and k == "code":
            code_idx = i
        if qty_idx < 0 and _hfos_header(v, _HFOS_QTY):
            qty_idx = i
        if cost_idx < 0 and _hfos_header(v, _HFOS_COST):
            cost_idx = i
        if total_idx < 0 and _hfos_header(v, _HFOS_TOTAL):
            total_idx = i
        if adj_idx < 0 and _hfos_header(v, _HFOS_ADJ):
            adj_idx = i
    has_code = code_idx >= 0
    has_amount = cost_idx >= 0 or qty_idx >= 0 or total_idx >= 0
    if not (has_code and has_amount):
        return None
    m = {}
    if code_idx >= 0:
        m["code"] = code_idx
    if qty_idx >= 0:
        m["qty"] = qty_idx
    if cost_idx >= 0:
        m["cost"] = cost_idx
    if total_idx >= 0:
        m["totalAmount"] = total_idx
    if adj_idx >= 0:
        m["adjFactor"] = adj_idx
    return m


def _hfos_code_like(s) -> bool:
    return bool(re.fullmatch(r"[A-Za-z]{1,8}[\-\.]?\d{1,8}[A-Za-z0-9]*",
                             str(s or "").strip()))


def _hfos_number(raw) -> float:
    try:
        s = str(raw or "").replace("\u00a0", "").replace("\u200b", "")
        s = re.sub(r"[₹,\s%]", "", s)
        v = float(s)
        return v
    except (ValueError, TypeError, AttributeError):
        return 0


def _hfos_guess(cells):
    """Exact HFOS guessRowFromCells: first code-like cell; numeric cells
    are those matching ^[\\d,.]+$ (₹/spaces stripped) EXCLUDING the code;
    adj = first cell containing '%'; total = last numeric when there are
    3+ numerics, else cost × qty (IEEE-754 float math, on purpose)."""
    code_idx = -1
    for i, c in enumerate(cells):
        if _hfos_code_like(c):
            code_idx = i
            break
    if code_idx == -1:
        return None
    numeric_idx = []
    for i, c in enumerate(cells):
        if i == code_idx:
            continue
        if re.fullmatch(r"[\d,.]+", str(c).replace("₹", "").replace(" ", "")):
            numeric_idx.append(i)
    pct_idx = next((i for i, c in enumerate(cells) if "%" in str(c)), -1)
    if len(numeric_idx) < 2:
        return None
    cost = _hfos_number(cells[numeric_idx[0]])
    qty = _hfos_number(cells[numeric_idx[1]])
    adj = str(cells[pct_idx]).strip() if pct_idx != -1 else "100%"
    if len(numeric_idx) >= 3:
        total = _hfos_number(cells[numeric_idx[-1]])
    else:
        total = cost * qty          # float multiply — the HFOS behaviour
    return {"code": cells[code_idx], "procedureCost": cost, "qty": qty,
            "adjFactor": adj, "totalAmount": total,
            "sourceText": "", "department": "", "ratePending": False,
            "ocrSuggestions": []}


_SEP = re.compile(r"^[-=_*\s]+$")
_SNO = re.compile(r"^(no\.?|s\.?no)$", re.I)


def _hfos_parse(text: str):
    """Return (rows, skipped) exactly as parseBillText does."""
    rows, skipped = [], []
    header = None
    lines = [ln.strip() for ln in str(text).replace("\r", "").split("\n")]
    lines = [ln for ln in lines
             if ln and not _SEP.match(ln) and ln.strip()]
    for line in lines:
        cells = _hfos_split_line(line)
        if len(cells) < 2:
            continue
        as_header = _hfos_detect(cells)
        if as_header:
            header = as_header
            continue
        if _SNO.match(cells[0].strip()):
            continue
        row = None
        if header is not None and len(cells) > max(header.values()):
            row = {
                "code": cells[header["code"]] if "code" in header else "",
                "qty": (_hfos_number(cells[header["qty"]])
                        if "qty" in header else 1.0),
                "procedureCost": (_hfos_number(cells[header["cost"]])
                                  if "cost" in header else 0.0),
                "adjFactor": (str(cells[header["adjFactor"]]).strip()
                              if "adjFactor" in header else "100%"),
                "totalAmount": (_hfos_number(cells[header["totalAmount"]])
                                if "totalAmount" in header else 0.0),
                "sourceText": line, "department": "", "ratePending": False,
                "ocrSuggestions": [],
            }
        elif len(cells) >= 9:
            row = {"code": cells[1],
                   "procedureCost": _hfos_number(cells[3]),
                   "qty": _hfos_number(cells[5]),
                   "adjFactor": str(cells[7]).strip(),
                   "totalAmount": _hfos_number(cells[8]),
                   "sourceText": line, "department": "",
                   "ratePending": False, "ocrSuggestions": []}
        elif len(cells) == 5:
            row = {"code": cells[0],
                   "procedureCost": _hfos_number(cells[1]),
                   "qty": _hfos_number(cells[2]),
                   "adjFactor": str(cells[3]).strip(),
                   "totalAmount": _hfos_number(cells[4]),
                   "sourceText": line, "department": "",
                   "ratePending": False, "ocrSuggestions": []}
        elif len(cells) >= 2:
            row = _hfos_guess(cells)
        if row is None and len(cells) < 2 and " " in line:
            row = _hfos_guess(line.split())
        if row is not None and str(row.get("code", "")).strip():
            if _hfos_code_like(row["code"]):
                rows.append(row)
            else:
                skipped.append(row)
        elif row is not None:
            skipped.append(row)
    return rows, skipped


# ---------------------------------------------------------------------------
# SYNTHETIC fixtures
# ---------------------------------------------------------------------------
F_HEADER = (
    "SYNTHETIC HEADER FIXTURE\n"
    "Code\tDescription\tQty\tRate\tAmount\n"
    "SYN001\tSynthetic service A\t2\t100.00\t200.00\n"
    "SYN002\tSynthetic service B\t10\t15.50\t155.00\n"
)
F_HFOS_HEADER = (
    "SYNTHETIC HFOS-STYLE HEADER\n"
    "Code\tProcedure Cost\tQty\tAdj Factor\tTotal Amount\n"
    "SYN003\t250.00\t2\t50%\t250.00\n"
)
F_POS9 = ("SYNTHETIC\n"
          "10\tSYN004\tSynthetic proc\t120.00\t1\t3\t-\t100%\t360.00\n")
F_POS5 = "SYN005\t45.00\t4\t100%\t180.00"
F_TAB5 = "SYN008\t7.50\t6\t100%\t45.00"
F_PIPE5 = "SYN006 | 12.50 | 2 | 100% | 25.00"
F_JUNK = ("JUNK HEADER\nCode\tQty\tCost\n"
          "hello world\n??\n-----\n-- end of export --\n")
F_NON_CODE = "abc\t1\t2\t3\t4"
F_DIGIT_CODE = "30049099\tSynthetic salt\t1\t10.00\t10.00"
# NOTE: HFOS splitLine only keeps TAB separators when the line yields
# >= 5 cells (its fall-through re-splits on 2+ spaces, which a 4-cell
# tab line does not have) — GovClaim matches that exactly, so the
# duplicate fixture uses a 5-column tab layout like every other one.
F_DUP = ("DUP HEADER\nCode\tDescription\tQty\tCost\tAmount\n"
         "CN001\tSynthetic service A\t1\t350.00\t350.00\n"
         "CN001\tSynthetic service B\t2\t350.00\t700.00\n")


def _cmp_row(ours: dict, hf: dict):
    """Assert one HFOS row == one GovClaim row on the comparable fields
    (Decimal vs HFOS float arithmetic, amounts to the paisa)."""
    assert ours["code"] == str(hf["code"]).strip()
    assert Decimal(ours["rate"]) == Decimal(str(hf["procedureCost"]))
    assert Decimal(ours["qty"]) == Decimal(str(hf["qty"]))
    ours_adj = normalize_adj_factor(ours["adj_factor"] or "100%")
    hf_adj = normalize_adj_factor(str(hf["adjFactor"]))
    assert ours_adj == hf_adj
    hf_total = Decimal(str(hf["totalAmount"])).quantize(Decimal("0.01"))
    raw = ours.get("amount_raw") or ours.get("amount")
    ours_total = parse_money(str(raw)) if raw not in (None, "") else None
    if ours_total is not None:
        assert ours_total == hf_total, (ours_total, hf_total)


def _rows(doc):
    return doc["rows"]


# ---------------------------------------------------------------------------
# Positional + tab + pipe + header fixtures
# ---------------------------------------------------------------------------
def test_header_paste_parity():
    ours = parse_portal(F_HEADER)["rows"]
    hf, _ = _hfos_parse(F_HEADER)
    assert len(ours) == len(hf) == 2
    for o, h in zip(ours, hf):
        _cmp_row(o, h)
    # the synthetic header's own total column is the portal bill total
    assert parse_portal(F_HEADER)["row_total"] == "355.00"


def test_hfos_style_header_with_adjustment_column():
    ours = parse_portal(F_HFOS_HEADER)["rows"]
    hf, _ = _hfos_parse(F_HFOS_HEADER)
    assert len(ours) == len(hf) == 1
    _cmp_row(ours[0], hf[0])
    # 250.00 × (2 × 50% = 1) = 250.00 — adj honoured end to end
    assert ours[0]["amount_raw"] == "250.00"


def test_positional_9_column_parity():
    ours = parse_portal(F_POS9)["rows"]
    hf, _ = _hfos_parse(F_POS9)
    assert len(ours) == len(hf) == 1
    _cmp_row(ours[0], hf[0])
    assert ours[0]["qty"] == "3"
    assert ours[0]["amount_raw"] == "360.00"


def test_positional_5_column_parity():
    ours = parse_portal(F_POS5)["rows"]
    hf, _ = _hfos_parse(F_POS5)
    assert len(ours) == len(hf) == 1
    _cmp_row(ours[0], hf[0])
    assert ours[0]["amount_raw"] == "180.00"


def test_tab_separated_data_parity():
    # (the whole fixture is one tab-separated data line)
    ours = parse_portal(F_TAB5)["rows"]
    hf, _ = _hfos_parse(F_TAB5)
    assert len(ours) == len(hf) == 1
    _cmp_row(ours[0], hf[0])


def test_pipe_separated_parity():
    ours = parse_portal(F_PIPE5)["rows"]
    hf, _ = _hfos_parse(F_PIPE5)
    assert len(ours) == len(hf) == 1
    _cmp_row(ours[0], hf[0])


# ---------------------------------------------------------------------------
# Validation, unknown rows, duplicates
# ---------------------------------------------------------------------------
def test_code_like_validation_and_retention():
    for bad in ("abc\t1\t2\t3\t4", "??\t1\t2\t3\t4", "123\t1\t2\t3\t4"):
        doc = parse_portal(bad)
        assert doc["row_count"] == 0, bad
        # GovClaim retains the line as evidence (HFOS moves it to skipped)
        assert doc["unrecognized"], bad
    # a short serial number is not a code for either parser
    hf_rows, hf_skipped = _hfos_parse("abc\t1\t2\t3\t4")
    assert hf_rows == [] and hf_skipped, "HFOS skips it too"


def test_unknown_and_separator_lines_never_become_rows():
    doc = parse_portal(F_JUNK)
    assert doc["row_count"] == 0
    texts = " | ".join(u["text"] for u in doc["unrecognized"])
    assert "hello world" in texts
    assert "??" in texts
    assert "-- end of export --" in texts
    # separators are evidence in GovClaim (HFOS pre-filters them silently)
    assert "-----" in texts


def test_digit_only_code_is_retained_but_hfos_skips_it():
    # deliberate divergence: _gate_pass also accepts 4–12 digit codes
    ours = parse_portal(F_DIGIT_CODE)["rows"]
    hf_rows, hf_skipped = _hfos_parse(F_DIGIT_CODE)
    assert len(ours) == 1 and ours[0]["code"] == "30049099"
    assert hf_rows == [] and hf_skipped, "HFOS would drop this line"
    # …and a 2-digit serial number stays out for both parsers
    assert parse_portal("12\tSynthetic\t1\t2.00\t2.00")["row_count"] == 0


def test_duplicate_codes_are_retained_and_flagged_not_merged():
    doc = parse_portal(F_DUP)
    assert doc["row_count"] == 2
    dupes = [r for r in doc["rows"] if r["code"] == "CN001"]
    assert len(dupes) == 2
    # both rows keep their own quantities/amounts — nothing merged
    assert sorted(r["qty"] for r in dupes) == ["1", "2"]
    # and compute prices BOTH rows (350 + 700 = 1050) and flags the
    # repeat as an issue — never silently merged like HFOS does
    res = compute_rows(dupes, scheme="cghs",
                       catalogue=CGHSRateCatalogue.load())
    assert [r["status"] for r in res["rows"]] == [STATUS_OK, STATUS_OK]
    assert res["totals"]["amount"] == "1,050.00"   # money_str format
    assert "duplicate code" in " ".join(res["rows"][1]["issues"])
    assert any(i["code"] == "CN001" for i in res["issues"])


def test_every_non_separator_line_is_accounted_for():
    for text in (F_HEADER, F_HFOS_HEADER, F_POS9, F_POS5, F_TAB5,
                 F_PIPE5, F_JUNK, F_NON_CODE, F_DIGIT_CODE, F_DUP):
        doc = parse_portal(text)
        kept = "\n".join(r["source_text"] for r in doc["rows"])
        kept += "\n" + "\n".join(u["text"] for u in doc["unrecognized"])
        for line in text.splitlines():
            line = line.strip()
            if not line or re.fullmatch(r"[-=_*\s]+", line):
                continue   # empty / pure separator
            if _hfos_detect(_hfos_split_line(line)):
                continue   # header lines become the column map for BOTH
            assert line in kept, f"line vanished: {line!r}"


# ---------------------------------------------------------------------------
# Decimal engine — float errors must never leak into amounts
# ---------------------------------------------------------------------------
def test_decimal_engine_has_no_float_errors():
    # 4.70 × 3: the float trap (4.7*3 == 14.099999999999998 in IEEE-754)
    assert float(4.7 * 3) != 14.10
    cat = CGHSRateCatalogue.load()
    res = compute_rows([{"code": "CN001", "qty": "3", "adj_factor": "100%",
                         "rate_override": "4.70"}],
                       scheme="cghs", catalogue=cat)
    assert res["rows"][0]["status"] == STATUS_OK
    assert res["rows"][0]["amount"] == "14.10"
    assert res["totals"]["amount"] == "14.10"
    # half of an odd amount: 7.05, not 7.04999…
    res2 = compute_rows([{"code": "CN001", "qty": "3", "adj_factor": "50%",
                          "rate_override": "4.70"}],
                        scheme="cghs", catalogue=cat)
    assert res2["rows"][0]["amount"] == "7.05"
    # parse side: a portal line whose float total would be 0.30000000000000004
    doc = parse_portal("SYN010\tSynthetic\t0.10\t3\t0.30")
    assert doc["rows"][0]["amount_raw"] == "0.30"
    assert Decimal("0.10") * 3 == Decimal("0.30")   # exact, no float drift


def test_source_portal_total_vs_calculated_amount_warning():
    cat = CGHSRateCatalogue.load()
    res = compute_rows([{"code": "CN001", "qty": "2", "rate": "350.00",
                         "adj_factor": "100%", "amount": "999.99"}],
                       scheme="cghs", catalogue=cat)
    assert res["rows"][0]["status"] == STATUS_MISMATCH
    assert "700.00" in (res["rows"][0]["issues"][0]
                        if res["rows"][0]["issues"] else "")
    # exact match stays clean
    ok = compute_rows([{"code": "CN001", "qty": "2", "rate": "350.00",
                        "adj_factor": "100%", "amount": "700.00"}],
                      scheme="cghs", catalogue=cat)
    assert ok["rows"][0]["status"] == STATUS_OK
    assert ok["rows"][0]["issues"] == []


# ---------------------------------------------------------------------------
# OCR suggestion parity (same substitutions, same variants)
# ---------------------------------------------------------------------------
def test_ocr_variants_match_hfos_exactly():
    subs = [("O", "0"), ("0", "O"), ("I", "1"), ("1", "I"), ("L", "1"),
            ("S", "5"), ("5", "S"), ("B", "8"), ("8", "B"), ("Z", "2"),
            ("2", "Z")]

    def hfos_variants(code: str):
        # exact HFOS generateOcrVariants: add every substitution result,
        # then delete the original code itself
        seen = []
        for r, o in subs:
            if r in code:
                v = code.replace(r, o)
                if v not in seen:
                    seen.append(v)
        return [v for v in seen if v != code]

    for code in ("CNOO1", "Z2Z", "B8ING", "12I", "SYN001", "plain"):
        assert generate_ocr_variants(code) == hfos_variants(code)


def test_adjustment_factor_parity():
    def hfos_adj(raw):
        # HFOS normalizeAdjFactor: '%' → /100, >1 → /100, else as-is,
        # NaN → 1 (GovClaim diverges for bad input: 0 → 0 → INVALID QTY)
        try:
            v = float(str(raw).replace("%", ""))
            if v != v:  # NaN
                return Decimal("1")
            if v > 1:
                return Decimal(str(v)) / Decimal(100)
            return Decimal(str(v))
        except (ValueError, TypeError):
            return Decimal("1")

    for raw in ("100%", "50%", "1", "0.5", "2", "100", "0.75", "abc", ""):
        ours = normalize_adj_factor(raw)
        assert ours == hfos_adj(raw), (raw, ours)
    # zero/negative factors normalize identically (0 → 0, -3 → -3); the
    # divergence is at compute time: GovClaim flags them INVALID QTY
    # instead of silently multiplying the row away like HFOS does
    assert normalize_adj_factor("0") == Decimal("0")
    res = compute_rows([{"code": "CN001", "qty": "2", "rate": "350.00",
                         "adj_factor": "0"}],
                       scheme="cghs", catalogue=CGHSRateCatalogue.load())
    assert res["rows"][0]["status"] == STATUS_INVALID_QTY
