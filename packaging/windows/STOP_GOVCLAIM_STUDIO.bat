@echo off
rem ============================================================
rem  GovClaim Studio - STOP (Windows portable, Phase 10)
rem  Stops ONLY GovClaim Studio. It never touches unrelated
rem  Python programs or any other process, needs no admin
rem  rights, and uses no PowerShell.
rem  Flat goto-based structure on purpose: no nested blocks,
rem  no parentheses inside echo lines - cmd-safe everywhere.
rem ============================================================
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "PIDFILE=%LOCALAPPDATA%\GovClaimStudio\govclaim.pid"
set "KILLED=0"
set "PID="

rem 1) Preferred: terminate exactly the PID recorded by the app.
if exist "%PIDFILE%" set /p PID=<"%PIDFILE%"
if not defined PID goto :fallback
tasklist /FI "PID eq !PID!" 2>nul | find /i "GovClaimStudio.exe" >nul
if errorlevel 1 goto :clearfile
echo Stopping GovClaim Studio by PID !PID!
taskkill /PID !PID! /T /F >nul 2>&1
set "KILLED=1"
:clearfile
del /q "%PIDFILE%" >nul 2>&1
goto :done

rem 2) Fallback: stop GovClaim Studio by its process image name ONLY.
:fallback
tasklist /FI "IMAGENAME eq GovClaimStudio.exe" 2>nul | find /i "GovClaimStudio.exe" >nul
if errorlevel 1 goto :done
echo Stopping GovClaim Studio by image name
taskkill /IM GovClaimStudio.exe /T /F >nul 2>&1
set "KILLED=1"

:done
if "!KILLED!"=="1" echo GovClaim Studio has been stopped.
if not "!KILLED!"=="1" echo GovClaim Studio does not appear to be running.
echo Claims and settings in %LOCALAPPDATA%\GovClaimStudio are untouched.
pause
endlocal
exit /b 0
