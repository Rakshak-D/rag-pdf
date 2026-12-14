@echo off
cd /d "%~dp0"
"rag-env\Scripts\python.exe" scripts\start_local_app.py --hosted
if errorlevel 1 pause
