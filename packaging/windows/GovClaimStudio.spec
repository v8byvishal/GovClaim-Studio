# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec — GovClaim Studio Windows x64 portable (onedir).

Run from the repository root:

    pyinstaller --noconfirm --clean packaging/windows/GovClaimStudio.spec

Layout produced (dist/GovClaimStudio/):
    GovClaimStudio.exe      console app, binds 127.0.0.1 only
    _internal\\...          Python runtime + dependencies + bundled
                            resources (app/static, data/fonts,
                            data/catalogue/cghs_rates.json)

Bundled explicitly because PyInstaller cannot see them through dynamic
imports or ``Path(__file__)`` resolution alone:

* app/static           — index.html + CSS/JS/templates (served by the app)
* data/fonts           — DejaVu TTFs used by app/pdfgen (rupee glyph)
* data/catalogue       — read-only CGHS rate catalogue (1,998 records)

Writable data (claims, imported Railway catalogue, DPAPI key, PID file)
is NEVER bundled — the frozen app redirects it to
%LOCALAPPDATA%\\GovClaimStudio (see app/paths.py).
"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

SPEC_DIR = Path(SPECPATH)
ROOT = SPEC_DIR.parent.parent

datas, binaries, hiddenimports = [], [], []

# Third-party packages that ship data files / submodules PyInstaller's
# static analysis misses (pdfminer operators, pypdfium2 native lib,
# fpdf2 fonts, PIL plugins, cryptography's backed binaries).
for _pkg in ("pdfminer", "pypdfium2", "fpdf", "PIL", "cryptography",
             "charset_normalizer", "cryptography_hazmat_openssl"):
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
]

# Every app module explicitly — many are imported inside functions
# (pdfgen, extraction, portal, rates, duplicates, railway_rates), which
# static analysis normally finds but is listed here so a future refactor
# cannot silently drop one from the bundle.
hiddenimports += [
    "app", "app.server", "app.storage", "app.crypto", "app.models",
    "app.catalogue", "app.money", "app.paths", "app.pdfgen", "app.portal",
    "app.rates", "app.railway_rates", "app.duplicates",
    # Phase 6/9.5 modules (crosswalk logic lives in app.server/app.rates)
    "app.admin", "app.settings", "app.local_rates",
    "app.overrides", "app.railway_workflow",
    # Phase 9.6 modules
    "app.standard_bill",
    "app.extraction", "app.extraction.config", "app.extraction.schema",
    "app.extraction.format_detect", "app.extraction.profiles",
    "app.extraction.ocr", "app.extraction.header", "app.extraction.layout",
    "app.extraction.departments", "app.extraction.finance",
    "app.extraction.reconcile", "app.extraction.models",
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

exe = EXE(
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

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="GovClaimStudio",
)
