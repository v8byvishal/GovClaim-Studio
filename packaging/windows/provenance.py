"""Emit exact binary and dependency provenance for Windows CI builds."""
from __future__ import annotations

import hashlib
import importlib.metadata as meta
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
STAGE = ROOT / "dist" / "GovClaim-Studio-Windows-Portable"
ZIP = ROOT / "dist" / "GovClaim-Studio-Windows-Portable.zip"


def main() -> None:
    for label, path in (("LAUNCHER", STAGE / "GovClaim Studio.exe"),
                        ("BACKEND", STAGE / "GovClaimStudio.exe"),
                        ("ZIP", ZIP),
                        ("INSTALLER", ROOT / "dist" / "GovClaim-Studio-Setup.exe")):
        if path.is_file():
            blob = path.read_bytes()
            print(f"::notice::PROVENANCE {label} {path.name} size={len(blob)} "
                  f"sha256={hashlib.sha256(blob).hexdigest()}", flush=True)
        else:
            print(f"::notice::PROVENANCE {label} MISSING", flush=True)
    versions = []
    for name in ("pyinstaller", "pdfplumber", "cryptography", "fpdf2",
                 "pypdfium2", "pillow", "pytest", "pdfminer.six"):
        try:
            versions.append(f"{name}=={meta.version(name)}")
        except meta.PackageNotFoundError:
            versions.append(f"{name}=ABSENT")
    print("::notice::PROVENANCE PKGS " + " ".join(versions), flush=True)


if __name__ == "__main__":
    main()
