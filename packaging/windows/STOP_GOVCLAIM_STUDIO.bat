@echo off
rem ============================================================
rem  GovClaim Studio - STOP (optional shortcut)
rem  The easiest way to close the app is the "Exit GovClaim Studio"
rem  button inside the application or the running status window.
rem  This bat stops ONLY the GovClaim Studio backend (never other
rem  programs), needs no admin rights, and uses no shell scripting.
rem ============================================================
setlocal enabledelayedexpansion
cd /d "%~dp0"

rem 1) Preferred: terminate exactly the PID recorded by the app.
set "PIDFILE=%LOCALAPPDATA%\GovClaimStudio\govclaim.pid"
set "KILLED=0"
if exist "%PIDFILE%" (
  set /p PID=<"%PIDFILE%"
  rem Remove PID first so the launcher treats this as an intentional stop.
  del /q "%PIDFILE%" >nul 2>&1
  if defined PID (
    tasklist /FI "PID eq !PID!" 2>nul | find /i "GovClaimStudio.exe" >nul
    if not errorlevel 1 (
      echo Stopping GovClaim Studio (PID !PID!) ...
      taskkill /PID !PID! /T /F >nul 2>&1
      set "KILLED=1"
    ) else (
      echo Recorded PID !PID! is not a running GovClaim Studio - ignored.
    )
    del /q "%PIDFILE%" >nul 2>&1
  )
)

rem 2) Fallback: stop GovClaim Studio by its process image name ONLY.
if "!KILLED!"=="0" (
  tasklist /FI "IMAGENAME eq GovClaimStudio.exe" 2>nul | find /i "GovClaimStudio.exe" >nul
  if not errorlevel 1 (
    echo Stopping GovClaim Studio by image name ...
    taskkill /IM GovClaimStudio.exe /T /F >nul 2>&1
    set "KILLED=1"
  )
)

if "!KILLED!"=="1" (
  echo GovClaim Studio has been stopped.
) else (
  echo GovClaim Studio does not appear to be running.
)
echo (Claims and settings in %%LOCALAPPDATA%%\GovClaimStudio are untouched.)
pause
endlocal & exit /b 0
