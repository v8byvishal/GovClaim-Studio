"""Strict quantity validation for payable procedure lines.

Every payable line requires an explicitly entered quantity greater than
zero. Zero, negative, blank, non-numeric or ambiguous quantities are
rejected outright — no implicit default of 1, no automatic half-day split
and no other quantity adjustment is ever applied. Fractional quantities
such as ``1.5`` are accepted when explicitly entered.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

__all__ = ["QuantityValidationError", "parse_payable_qty", "valid_qty"]

_QTY_RE = re.compile(r"^\d+(?:\.\d+)?$")

_MESSAGE = (
    "Quantity must be explicitly entered as a number greater than zero; "
    "zero, negative, blank and non-numeric quantities are rejected "
    "(no automatic half-day or other quantity adjustment)."
)


class QuantityValidationError(ValueError):
    """Raised when a payable line has a missing, invalid or non-positive qty."""


def parse_payable_qty(raw) -> Decimal:
    """Return the exact Decimal quantity, or raise QuantityValidationError.

    Floats are accepted only through ``str`` conversion so binary float
    noise never enters arithmetic. Strings must be plain decimal numbers
    (``1``, ``2``, ``1.5``); commas, units, signs, exponents and blanks
    are not guessed.
    """
    if raw is None or isinstance(raw, bool):
        raise QuantityValidationError(f"Missing quantity. {_MESSAGE}")
    if isinstance(raw, Decimal):
        value = raw
    elif isinstance(raw, int):
        value = Decimal(raw)
    elif isinstance(raw, float):
        value = Decimal(str(raw))
    else:
        text = str(raw).strip()
        if not text:
            raise QuantityValidationError(f"Empty quantity. {_MESSAGE}")
        if not _QTY_RE.fullmatch(text):
            raise QuantityValidationError(
                f"Invalid quantity {raw!r}. {_MESSAGE}")
        try:
            value = Decimal(text)
        except InvalidOperation as exc:
            raise QuantityValidationError(
                f"Invalid quantity {raw!r}. {_MESSAGE}") from exc
    if not value.is_finite() or value <= 0:
        raise QuantityValidationError(
            f"Invalid quantity {raw!r}. {_MESSAGE}")
    return value


def valid_qty(raw) -> bool:
    """True only when ``raw`` is an explicitly entered quantity > 0."""
    try:
        parse_payable_qty(raw)
    except QuantityValidationError:
        return False
    return True
