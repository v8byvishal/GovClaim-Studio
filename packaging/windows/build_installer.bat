@echo off
setlocal
rem ============================================================
rem  GovClaim Studio - per-user Windows installer builder
rem  Requires the onedir portable package produced by assemble.py
rem  and Inno Setup 6 (preinstalled on Windows GitHub runners).
rem  No admin rights, no PowerShell, no Node.js, no Docker.
rem ============================================================
set "REPO=%~dp0..\.."
for %%I in ("%REPO%") do set "REPO=%%~fI"
pushd "%REPO%" || exit /b 1

set "STAGE=%CD%\dist\GovClaim-Studio-Windows-Portable"
set "OUT=%CD%\dist"
if not exist "%STAGE%\GovClaim Studio.exe" (
  echo ERROR: onedir package missing at "%STAGE%". Run build_windows.bat first.
  popd & exit /b 1
)

set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
  for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do set "ISCC=%%I"
)
if not exist "%ISCC%" (
  echo ERROR: Inno Setup 6 compiler ISCC.exe not found.
  popd & exit /b 1
)

echo === Compiling per-user installer with Inno Setup
"%ISCC%" /DStageDir="%STAGE%" /DOutputDir="%OUT%" "packaging\windows\installer\GovClaimStudio.iss"
if errorlevel 1 (
  echo ERROR: Inno Setup compilation failed.
  popd & exit /b 1
)
if not exist "%OUT%\GovClaim-Studio-Setup.exe" (
  echo ERROR: installer output not found.
  popd & exit /b 1
)
echo === Installer OK: %OUT%\GovClaim-Studio-Setup.exe
popd
exit /b 0
