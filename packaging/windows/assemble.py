"""Assemble the GovClaim Studio Windows portable package.

Run from the repository root after a successful PyInstaller build:

    python packaging/windows/assemble.py

Produces (inside the repo):

    dist/GovClaim-Studio-Windows-Portable/
        GovClaim Studio.exe         (one-click GUI launcher, onedir bootloader)
        GovClaimStudio.exe          (local HTTP backend, 127.0.0.1 only)
        _internal\\...              (shared Python runtime + bundled resources)
        START_GOVCLAIM_STUDIO.bat
        STOP_GOVCLAIM_STUDIO.bat
        README_WINDOWS_ENGLISH.md
        BUILD_INFO.txt
    dist/GovClaim-Studio-Windows-Portable.zip

The ZIP contains ONLY those files — no claims, no keys, no runtime data,
no .git, no caches (Phase 10 packaging rules).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "dist"
STAGE = DIST / "GovClaim-Studio-Windows-Portable"
EXE_DIR = DIST / "GovClaimStudio"
ZIP_PATH = DIST / "GovClaim-Studio-Windows-Portable.zip"
WINDOWING = ROOT / "packaging" / "windows"

# Files that must never enter the package even if present in dist/.
FORBIDDEN_PARTS = {".git", ".venv", "__pycache__", "tests", "claims"}


def _git_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
            text=True, timeout=15,
        )
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return "unknown"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_info() -> str:
    import PyInstaller
    import platform

    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    return "\n".join([
        "GovClaim Studio - Windows portable build information",
        "====================================================",
        f"built_utc        : {stamp}",
        f"git_commit       : {_git_sha()}",
        f"python           : {sys.version.split()[0]} "
        f"({platform.machine()})",
        f"pyinstaller      : {PyInstaller.__version__}",
        "mode             : onedir (windowed launcher + hidden backend)",
        "target_platform  : Windows 10/11 x64",
        "bind_address     : 127.0.0.1 only",
        "user_data        : %LOCALAPPDATA%\\GovClaimStudio",
        "encryption       : AES-256-GCM key wrapped by Windows DPAPI "
        "(CurrentUser)",
        "",
    ])


def main() -> int:
    if not (EXE_DIR / "GovClaimStudio.exe").is_file():
        print(f"ERROR: {EXE_DIR / 'GovClaimStudio.exe'} not found - "
              "run PyInstaller first.", file=sys.stderr)
        return 1
    if not (EXE_DIR / "GovClaim Studio.exe").is_file():
        print(f"ERROR: {EXE_DIR / 'GovClaim Studio.exe'} not found - "
              "run PyInstaller first.", file=sys.stderr)
        return 1
    if not (WINDOWING / "START_GOVCLAIM_STUDIO.bat").is_file():
        print("ERROR: START_GOVCLAIM_STUDIO.bat missing.", file=sys.stderr)
        return 1

    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    # Whole onedir bundle at package root: both EXEs share one _internal
    # folder, so neither executable self-extracts an embedded archive.
    shutil.copytree(EXE_DIR, STAGE, dirs_exist_ok=True)
    for name in ("START_GOVCLAIM_STUDIO.bat", "STOP_GOVCLAIM_STUDIO.bat",
                 "README_WINDOWS_ENGLISH.md"):
        shutil.copy2(WINDOWING / name, STAGE / name)
    (STAGE / "BUILD_INFO.txt").write_text(build_info(), encoding="utf-8")

    # Belt-and-braces: refuse to ship forbidden content.
    for path in STAGE.rglob("*"):
        if path.is_dir():
            continue
        parts = set(path.relative_to(STAGE).parts)
        if parts & FORBIDDEN_PARTS:
            print(f"ERROR: forbidden file in package: {path}", file=sys.stderr)
            return 1
        if path.suffix.lower() in {".pdf", ".bin", ".enc"} and \
                path.name != "GovClaimStudio.exe":
            # encrypted claim files / key material must never ship
            if "claims" in parts or path.name == "claim_key.bin":
                print(f"ERROR: sensitive file in package: {path}",
                      file=sys.stderr)
                return 1

    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    entries = 0
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(STAGE.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(STAGE))
                entries += 1

    size = ZIP_PATH.stat().st_size
    digest = _sha256(ZIP_PATH)
    print(f"package : {STAGE}")
    print(f"zip     : {ZIP_PATH}")
    print(f"entries : {entries}")
    print(f"size    : {size} bytes")
    print(f"sha256  : {digest}")
    (DIST / "BUILD_INFO.txt").write_text(
        (STAGE / "BUILD_INFO.txt").read_text(encoding="utf-8")
        + f"zip_name        : {ZIP_PATH.name}\n"
        + f"zip_size_bytes  : {size}\n"
        + f"zip_sha256      : {digest}\n"
        + f"zip_entries     : {entries}\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
