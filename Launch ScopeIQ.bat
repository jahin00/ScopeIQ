@echo off
title ScopeIQ
cd /d "%~dp0"

where python >nul 2>nul
if %errorlevel% neq 0 (
  echo.
  echo Python was not found on this computer.
  echo Install it once from https://www.python.org/downloads/  ^(tick "Add python.exe to PATH"^), then double-click this file again.
  echo.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\streamlit.exe" (
  echo ============================================================
  echo  First run only: creating a private environment and
  echo  installing the app. This needs internet ONE time.
  echo  Later runs work fully OFFLINE.
  echo ============================================================
  python -m venv .venv
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if %errorlevel% neq 0 (
    echo.
    echo Setup failed - check your internet connection and try again.
    pause
    exit /b 1
  )
)

rem New libraries (Word/PDF brief support) install once if missing; skipped when already present, so later runs stay offline.
".venv\Scripts\python.exe" -c "import docx, pypdf" >nul 2>nul
if %errorlevel% neq 0 (
  echo Installing new file support (Word/PDF briefs) - one time, needs internet...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)

powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing -Uri 'http://localhost:8502/_stcore/health' -TimeoutSec 2).StatusCode | Out-Null; exit 0 } catch { exit 1 }"
if %errorlevel% equ 0 goto open_app

echo Starting the ScopeIQ engine in the background...
start "ScopeIQ Server" /min ".venv\Scripts\streamlit.exe" run app.py --server.headless true --server.port 8502

for /l %%i in (1,1,60) do (
  powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing -Uri 'http://localhost:8502/_stcore/health' -TimeoutSec 2).StatusCode | Out-Null; exit 0 } catch { exit 1 }"
  if not errorlevel 1 goto open_app
  timeout /t 1 /nobreak >nul
)
echo.
echo The engine did not start in time. Open the minimised "ScopeIQ Server" window to see the error.
pause
exit /b 1

:open_app
set "EDGE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if not exist "%EDGE%" set "EDGE=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
if exist "%EDGE%" (
  start "" "%EDGE%" --app=http://localhost:8502 --user-data-dir="%LOCALAPPDATA%\ScopeIQ\AppProfile" --window-size=1440,920
  goto done
)
set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
if exist "%CHROME%" (
  start "" "%CHROME%" --app=http://localhost:8502 --user-data-dir="%LOCALAPPDATA%\ScopeIQ\AppProfile" --window-size=1440,920
  goto done
)
start "" http://localhost:8502

:done
echo.
echo ============================================================
echo  ScopeIQ is open in its own app window.
echo  The minimised "ScopeIQ Server" window is the engine -
echo  keep it running while you work.
echo  To stop completely, run "Stop ScopeIQ.bat".
echo ============================================================
echo.
timeout /t 8 >nul
