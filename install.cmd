@echo off
rem ---------------------------------------------------------------------------
rem  Double-click this file to install the "Restart DeepSeek Harness" menu item.
rem
rem  IMPORTANT: this file must stay PURE ASCII with CRLF line endings.
rem  cmd.exe decodes a .cmd using the OEM code page (936 on zh-CN).  A UTF-8
rem  Chinese character is 3 bytes, which 936 reads as 2+ bytes and desyncs the
rem  line, so the next line loses its first character and every command breaks
rem  ("'cho' is not recognized", "'pause'" mangled, etc).
rem  All Chinese user-facing text lives in the .ps1 instead - PowerShell handles
rem  UTF-8 with BOM correctly.
rem ---------------------------------------------------------------------------
setlocal
title DeepSeek Harness - install Restart menu item

set "HERE=%~dp0"
set "PS1=%HERE%scripts\install_restart_menu.ps1"
set "LOG=%HERE%install.log"

if not exist "%PS1%" goto :missing

echo ============================================================
echo   Add "Restart DeepSeek Harness" above "Quit"
echo ============================================================
echo.
echo   script : %PS1%
echo   log    : %LOG%
echo.
echo   A UAC prompt will appear - click "Yes".
echo   The app closes by itself and reopens a few seconds later.
echo.
echo   Requesting administrator rights...
echo.

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -LogPath "%LOG%" %*
set "RC=%ERRORLEVEL%"

echo.
if not exist "%LOG%" goto :report
echo ---------- install.log (last 30 lines) ----------
powershell.exe -NoProfile -Command "Get-Content -LiteralPath '%LOG%' -Tail 30 -Encoding UTF8"
echo -----------------------------------------------------
:report
echo.
if "%RC%"=="0" (
  echo   [OK] Patch applied. The app is restarting.
  echo        After it reopens, open the "Application" menu -
  echo        "Restart DeepSeek Harness" sits right above "Quit".
) else (
  echo   [FAILED] exit code %RC%
  echo            See the log above, or open:
  echo            %LOG%
)
echo.
pause
exit /b %RC%

:missing
echo   [ERROR] scripts\install_restart_menu.ps1 not found next to this file.
echo           expected: %PS1%
echo.
pause
exit /b 1
