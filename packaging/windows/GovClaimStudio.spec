# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec — GovClaim Studio Windows x64 portable (onedir).

Run from the repository root:

    pyinstaller --noconfirm --clean packaging/windows/GovClaimStudio.spec

Layout produced:
    dist/GovClaim Studio.exe        one-file GUI launcher (windowed, no console)
    dist/GovClaimStudio/
        GovClaimStudio.exe          backend local HTTP server (127.0.0.1 only)
        _internal\\...              Python runtime + dependencies + bundled
                                    resources (app/static, data/fonts,
                                    data/catalogue/cghs_rates.json,
                                    app.py, reference/original_legacy_app.zip)

The launcher is built as a standalone one-file EXE so the copy at the root
of the portable package needs no sibling _internal directory; it locates
GovClaimStudio\\GovClaimStudio.exe relative to its own executable.

Bundled explicitly because PyInstaller cannot see them through dynamic
imports or ``Path(__file__)`` resolution alone:

* app/static                      — index.html + CSS/JS/templates/PDF.js
* data/fonts                      — DejaVu TTFs used by app/pdfgen (rupee glyph)
* data/catalogue/cghs_rates.json  — read-only 2,594-code CGHS master catalogue
* app.py                          — secure launcher verified by app.entry_guard
* reference/original_legacy_app.zip — non-executable historical archive
                                    verified by app.entry_guard at startup

Writable data (claims, imported Railway catalogue, DPAPI key, PID file,
diagnostic logs) is NEVER bundled — the frozen app redirects it to
%LOCALAPPDATA%\\GovClaimStudio (see app/paths.py).
"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

SPEC_DIR = Path(SPECPATH)
ROOT = SPEC_DIR.parent.parent

datas, binaries, hiddenimports = [], [], []

# Third-party packages that ship data files / submodules PyInstaller's
# static analysis misses (pdfplumber/pdfminer operators, pypdfium2 native
# lib, fpdf2 fonts, PIL plugins, cryptography's backed binaries).
for _pkg in ("pdfplumber", "pdfminer", "pypdfium2", "fpdf", "PIL",
             "cryptography", "charset_normalizer", "cryptography_hazmat_openssl"):
    try:
        _d, _b, _h = collect_all(_pkg)
        datas += _d
        binaries += _b
        hiddenimports += _h
    except Exception:
        pass

# Application resources (read-only, resolved via app.paths.resource_root)
datas += [
    (str(ROOT / "app" / "static"), "app/static"),
    (str(ROOT / "data" / "fonts"), "data/fonts"),
    (str(ROOT / "data" / "catalogue" / "cghs_rates.json"),
     "data/catalogue"),
    (str(ROOT / "app.py"), "."),
    (str(ROOT / "reference" / "original_legacy_app.zip"), "reference"),
]

# Every app module explicitly — many are imported inside functions
# (pdfgen, extraction, portal, rates, duplicates, railway_rates), which
# static analysis normally finds but is listed here so a future refactor
# cannot silently drop one from the bundle.
hiddenimports += [
    "app", "app.auth", "app.entry_guard", "app.server", "app.storage", "app.crypto", "app.models",
    "app.catalogue", "app.money", "app.paths", "app.pdfgen", "app.portal",
    "app.rates", "app.railway_rates", "app.duplicates",
    "app.qty", "app.bill", "app.billpdf", "app.state_store",
    "app.legacy_compat", "app.extraction", "app.extraction.departments",
    "app.extraction.finance", "app.extraction.generic", "app.extraction.header",
    "app.extraction.layout", "app.extraction.models", "app.extraction.reconcile",
    "app.extraction.review", "app.extraction.sections",
]

a = Analysis(
    [str(SPEC_DIR / "entry.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pydoc", "doctest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

backend_exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GovClaimStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
)

# One-click launcher: stdlib-only GUI (ctypes Win32), no console window.
# Built as a one-file EXE (exclude_binaries=False) so it can live at the
# portable package root without a sibling _internal folder.
launcher_a = Analysis(
    [str(SPEC_DIR / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pydoc", "doctest"],
    noarchive=False,
)
launcher_pyz = PYZ(launcher_a.pure)
launcher_exe = EXE(
    launcher_pyz,
    launcher_a.scripts,
    launcher_a.binaries,
    launcher_a.datas,
    exclude_binaries=False,
    name="GovClaim Studio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    backend_exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="GovClaimStudio",
)
