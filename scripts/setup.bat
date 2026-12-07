@echo off
rem QuickCompare Deal Hunter - one-time setup. Safe to re-run (idempotent).
setlocal
cd /d "%~dp0.."
echo === QuickCompare Deal Hunter setup ===
where py >nul 2>nul || (echo Python launcher "py" not found. Install Python 3.12 from python.org first. & exit /b 1)
if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment with Python 3.12...
  py -3.12 -m venv .venv || (echo Could not create venv with Python 3.12. & exit /b 1)
)
echo Installing pinned dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt || exit /b 1
rem Microsoft Edge (preinstalled on Windows 11) is used, so no extra browser download is needed.
if not exist ".env" (
  copy ".env.example" ".env" >nul
  echo Created .env from .env.example - open it and paste your bot token and chat id.
)
echo.
echo --- Self-check ---
".venv\Scripts\python.exe" main.py check
echo.
echo --- Unit tests (mock data, no network) ---
".venv\Scripts\python.exe" -m pytest -q
echo.
echo --- Telegram test message ---
".venv\Scripts\python.exe" main.py test-telegram
echo.
echo Next: run scripts\start.bat (or install auto-start with scripts\install_scheduler.ps1).
endlocal
