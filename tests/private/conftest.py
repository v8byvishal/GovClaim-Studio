"""Private-source fixtures — require the five original patient bill PDFs.

These tests run only in the private workspace where the source PDFs are
available. They are never distributed (see PHASE_2_1_CORRECTION_REPORT.md);
the distributable suite under tests/ does not depend on them.
"""
from __future__ import annotations

import pathlib

import pytest

from app.extraction import extract_bill

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
BILL_FILES = ["35394.pdf", "39538(1).pdf", "43252.pdf", "43514.pdf", "44061.pdf"]


def _require_sources() -> None:
    missing = [name for name in BILL_FILES if not (ROOT / name).exists()]
    if missing:
        pytest.skip(f"private source PDFs unavailable: {missing}")


@pytest.fixture(scope="session")
def bills() -> dict:
    """Extract all five original bills once (deterministic, ~35 s total)."""
    _require_sources()
    return {name: extract_bill(str(ROOT / name)) for name in BILL_FILES}


@pytest.fixture(scope="session")
def bill_35394(bills):
    return bills["35394.pdf"]


@pytest.fixture(scope="session")
def bill_39538(bills):
    return bills["39538(1).pdf"]


@pytest.fixture(scope="session")
def bill_43252(bills):
    return bills["43252.pdf"]


@pytest.fixture(scope="session")
def bill_43514(bills):
    return bills["43514.pdf"]


@pytest.fixture(scope="session")
def bill_44061(bills):
    return bills["44061.pdf"]
