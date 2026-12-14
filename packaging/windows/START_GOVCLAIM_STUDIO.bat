@echo off
rem ============================================================
rem  GovClaim Studio - START (Windows portable, Phase 10)
rem  Runs the local application and opens the default browser.
rem  - No admin rights, no PowerShell, no ExecutionPolicy changes.
rem  - Binds 127.0.0.1 only (never the hospital network).
rem  - If this window is closed, the application stops.
rem  Flat goto-based structure on purpose: no nested blocks,
rem  no parentheses inside echo lines - cmd-safe everywhere.
rem ============================================================
setlocal
cd /d "%~dp0"

if not exist "GovClaimStudio\GovClaimStudio.exe" goto :missing

echo Starting GovClaim Studio ... keep this window open
echo If the browser does not open by itself, visit: http://127.0.0.1:8765/
echo.
"GovClaimStudio\GovClaimStudio.exe"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :err
endlocal
exit /b 0

:err
echo.
echo GovClaim Studio stopped with an error, code %RC%.
echo The message above explains what went wrong.
echo If the port is already in use, another copy may be running:
echo run STOP_GOVCLAIM_STUDIO.bat first, then start again.
echo.
pause
endlocal & exit /b %RC%

:missing
echo.
echo ERROR: GovClaimStudio\GovClaimStudio.exe not found.
echo Extract the FULL zip first, then run this file again.
echo.
pause
endlocal
exit /b 1
