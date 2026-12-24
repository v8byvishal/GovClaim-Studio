"""Emit exact binary, DLL and dependency provenance for Windows CI builds."""
from __future__ import annotations

import hashlib
import importlib.metadata as meta
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
STAGE = ROOT / "dist" / "GovClaim-Studio-Windows-Portable"
ZIP = ROOT / "dist" / "GovClaim-Studio-Windows-Portable.zip"


def notice(message: str) -> None:
    print("::notice::" + message, flush=True)


def describe(path: pathlib.Path, label: str) -> None:
    if path.is_file():
        blob = path.read_bytes()
        notice(f"{label} {path.name} size={len(blob)} "
               f"sha256={hashlib.sha256(blob).hexdigest()}")
    else:
        notice(f"{label} {path.name} MISSING")


def main() -> None:
    describe(STAGE / "GovClaim Studio.exe", "BINARY")
    describe(STAGE / "GovClaimStudio" / "GovClaimStudio.exe", "BINARY")
    describe(ZIP, "ZIP")
    internal = STAGE / "GovClaimStudio" / "_internal"
    for dll in sorted(internal.glob("*.dll"))[:20]:
        describe(dll, "DLL")
    for name in ("pyinstaller", "pdfplumber", "cryptography", "fpdf2",
                 "pypdfium2", "pillow", "pytest"):
        try:
            notice(f"PKG {name}=={meta.version(name)}")
        except meta.PackageNotFoundError:
            notice(f"PKG {name}=ABSENT")


if __name__ == "__main__":
    main()
