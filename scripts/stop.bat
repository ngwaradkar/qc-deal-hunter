@echo off
rem Ask the deal hunter to stop; force-stop only this project's "main.py serve"
rem process if it has not exited after ~60 s.
cd /d "%~dp0.."
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop.ps1"
