@echo off
setlocal
rem ============================================================
rem  GovClaim Studio - Windows build script (Phase 10)
rem  Produces:  dist\GovClaim-Studio-Windows-Portable.zip
rem  Requires:  Windows 10/11 x64, Python 3.13 x64, internet for
rem              pip. NO admin rights, NO PowerShell.
rem  Usage:     build_windows.bat  [repo-root]
rem  Optional:  set PYTHON=<path-to-python.exe> to reuse an existing
rem              interpreter/venv instead of creating .venv via py -3.13.
rem ============================================================
set "REPO=%~1"
if "%REPO%"=="" set "REPO=%~dp0..\.."
for %%I in ("%REPO%") do set "REPO=%%~fI"
if not exist "%REPO%\app\server.py" (
  echo ERROR: "%REPO%" does not look like the GovClaim-Studio repository.
  echo        Pass the repository root as the first argument.
  exit /b 1
)
echo === Repo: %REPO%
pushd "%REPO%" || exit /b 1

if defined PYTHON (
  set "VENV_PY=%PYTHON%"
  echo === Using provided Python: %VENV_PY%
) else (
  echo === Creating virtual environment .venv with py -3.13
  if not exist ".venv\Scripts\python.exe" py -3.13 -m venv .venv
  set "VENV_PY=%CD%\.venv\Scripts\python.exe"
)

echo === Verifying Python is 64-bit ^>= 3.13
"%VENV_PY%" -c "import platform,sys; ok=platform.machine().lower() in ('amd64','x86_64') and sys.version_info>=(3,13); print(sys.version); sys.exit(0 if ok else 1)"
if errorlevel 1 (
  echo ERROR: need 64-bit Python 3.13 or newer: https://www.python.org/downloads/
  popd & exit /b 1
)

echo === Upgrading pip
"%VENV_PY%" -m pip install --upgrade pip

echo === Installing runtime + build dependencies
"%VENV_PY%" -m pip install -r requirements.txt -r packaging\windows\requirements-build.txt
if errorlevel 1 (
  echo ERROR: dependency installation failed.
  popd & exit /b 1
)

echo === Cleaning previous build outputs
if exist "build" rmdir /s /q "build"
if exist "dist\GovClaimStudio" rmdir /s /q "dist\GovClaimStudio"
if exist "dist\GovClaim-Studio-Windows-Portable" rmdir /s /q "dist\GovClaim-Studio-Windows-Portable"
if exist "dist\GovClaim-Studio-Windows-Portable.zip" del /q "dist\GovClaim-Studio-Windows-Portable.zip"

echo === Building the portable EXE (PyInstaller onedir)
"%VENV_PY%" -m PyInstaller --noconfirm --clean packaging\windows\GovClaimStudio.spec
if errorlevel 1 (
  echo ERROR: PyInstaller build failed.
  popd & exit /b 1
)

echo === Assembling the portable package
"%VENV_PY%" "packaging\windows\assemble.py"
if errorlevel 1 (
  echo ERROR: package assembly failed.
  popd & exit /b 1
)

echo.
echo === Build OK
type "dist\BUILD_INFO.txt"
echo.
echo ZIP: %CD%\dist\GovClaim-Studio-Windows-Portable.zip
popd
exit /b 0
