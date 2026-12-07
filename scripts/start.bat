@echo off
rem Start the deal hunter in the background (no console window). The first scan
rem starts ~10 seconds after launch. A minimized Edge window appears during scans.
cd /d "%~dp0.."
if exist "data\stop.flag" del "data\stop.flag"
start "QuickCompare Deal Hunter" /min ".venv\Scripts\pythonw.exe" main.py serve
echo Started. Logs: %CD%\logs\deal_hunter.log
