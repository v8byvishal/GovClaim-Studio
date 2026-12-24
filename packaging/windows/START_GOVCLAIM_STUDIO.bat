@echo off
rem ============================================================
rem  GovClaim Studio - START (optional shortcut)
rem  The primary way to open the app is to double-click
rem  "GovClaim Studio.exe" in this folder. This bat simply calls
rem  that same one-click launcher. No admin rights, no shell scripting.
rem ============================================================
setlocal
cd /d "%~dp0"

if not exist "GovClaim Studio.exe" (
  echo.
  echo  ERROR: "GovClaim Studio.exe" not found.
  echo  Extract the FULL portable ZIP into one folder first.
  echo.
  pause
  exit /b 1
)

"GovClaim Studio.exe"
exit /b %ERRORLEVEL%
