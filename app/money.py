"""Money: Decimal-based rupee amounts and integer-paise helpers.

All monetary values in GovClaim Studio flow through this module.
Floats are never used for money. Printed source strings are preserved
verbatim by callers; parsing here is strict and never guesses.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

PAISE_PER_RUPEE = 100
_Paise = int

__all__ = [
    "PAISE_PER_RUPEE",
    "parse_money",
    "quantize_paise",
    "to_paise",
    "from_paise",
    "add_paise",
    "money_str",
    "number_to_words",
]


def number_to_words(value: Decimal | str) -> str:
    """Spell a rupee amount in words — Indian numbering, two decimals.

    Port of the HFOS ``numberToWords()`` (e.g. ``355`` → ``"Three
    Hundred Fifty Five Rupees Only"``, ``1234.56`` → ``"One Thousand Two
    Hundred Thirty Four Rupees and Fifty Six Paise Only"``). Pure
    formatting of an already-computed Decimal — it never calculates or
    alters a monetary value; the Decimal engine stays the only source of
    arithmetic.
    """
    ones = ("", "One", "Two", "Three", "Four", "Five", "Six", "Seven",
            "Eight", "Nine", "Ten", "Eleven", "Twelve", "Thirteen",
            "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen",
            "Nineteen")
    tens = ("", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty",
            "Seventy", "Eighty", "Ninety")

    def two(n: int) -> str:
        if n < 20:
            return ones[n]
        t, o = divmod(n, 10)
        return tens[t] + ((" " + ones[o]) if o else "")

    def three(n: int) -> str:
        if n < 100:
            return two(n)
        h, rest = divmod(n, 100)
        return ones[h] + " Hundred" + ((" " + two(rest)) if rest else "")

    def convert(n: int) -> str:
        if n == 0:
            return "Zero"
        crore, rest = divmod(n, 10_000_000)
        lakh, rest = divmod(rest, 100_000)
        thousand, rest = divmod(rest, 1_000)
        parts = []
        if crore:
            parts.append(convert(crore) + " Crore")
        if lakh:
            parts.append(two(lakh) + " Lakh")
        if thousand:
            parts.append(two(thousand) + " Thousand")
        if rest:
            parts.append(three(rest))
        return " ".join(parts)

    amount = value if isinstance(value, Decimal) else parse_money(str(value))
    negative = amount < 0
    abs_amount = quantize_paise(abs(amount))
    rupees = int(abs_amount)                      # floor — always ≥ 0 here
    paise = int((abs_amount - rupees) * 100)
    words = ("Minus " if negative else "") + convert(rupees) + " Rupees"
    if paise:
        words += " and " + convert(paise) + " Paise"
    return words + " Only"


def parse_money(raw: str) -> Decimal:
    """Parse a printed money string (e.g. '1,551,853.00', '23,830.11') to Decimal.

    Accepts optional currency marks/spaces. Raises ValueError on malformed
    input — callers must keep the raw string as evidence instead of guessing.
    """
    if raw is None:
        raise ValueError("money value is None")
    s = str(raw).strip().replace("₹", "").replace("`", "").replace(" ", "")
    if not s:
        raise ValueError("empty money value")
    # keep digits, sign, dot, and comma-grouping only
    allowed = set("0123456789-.,")
    if not set(s) <= allowed:
        raise ValueError(f"malformed money value: {raw!r}")
    s = s.replace(",", "")
    try:
        value = Decimal(s)
    except InvalidOperation as exc:
        raise ValueError(f"malformed money value: {raw!r}") from exc
    if -value.as_tuple().exponent > 2:
        raise ValueError(f"sub-paise precision is not accepted: {raw!r}")
    return quantize_paise(value)


def quantize_paise(value: Decimal) -> Decimal:
    """Quantize to exactly 2 decimal places (paise), half-up, as printed on bills."""
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def to_paise(value: Decimal) -> _Paise:
    """Convert a Decimal rupee amount to integer paise (exact, no floats).

    Raises ValueError on sub-paise precision instead of silently rounding —
    source values must never be altered without a flag.
    """
    d = Decimal(value)
    paise = d * PAISE_PER_RUPEE
    if paise != paise.to_integral_value():
        raise ValueError(f"amount has sub-paise precision: {value!r}")
    return int(paise)


def from_paise(paise: _Paise) -> Decimal:
    """Convert integer paise back to a Decimal rupee amount."""
    if not isinstance(paise, int) or isinstance(paise, bool):
        raise TypeError("paise must be int")
    return quantize_paise(Decimal(paise) / PAISE_PER_RUPEE)


def add_paise(*amounts: Decimal) -> Decimal:
    """Sum Decimal amounts exactly via integer paise."""
    return from_paise(sum(to_paise(a) for a in amounts))


def money_str(value: Decimal) -> str:
    """Render a Decimal amount exactly as bills print it (e.g. '1,551,853.00')."""
    q = quantize_paise(value)
    sign = "-" if q < 0 else ""
    digits = f"{abs(q):,.2f}"
    return sign + digits
