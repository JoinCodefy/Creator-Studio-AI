@echo off
cd /d "%~dp0"
set PYTHONPATH=%~dp0backend
"%~dp0.venv\Scripts\python.exe" "%~dp0desktop\launcher.py"
