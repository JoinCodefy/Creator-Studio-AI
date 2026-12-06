@echo off
cd /d "%~dp0backend"
set PYTHONPATH=%~dp0backend
echo Starting Creator Studio AI local server at http://127.0.0.1:3000 ...
start "" http://127.0.0.1:3000
"%~dp0.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 3000
