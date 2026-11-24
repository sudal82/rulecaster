@echo off
chcp 65001 >nul
cd /d "%~dp0.."
start "" http://localhost:8000/listen.html
backend\.venv\Scripts\python -m uvicorn main:app --app-dir backend --port 8000
pause
