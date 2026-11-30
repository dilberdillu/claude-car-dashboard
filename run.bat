@echo off
REM Start the car dashboard on Windows. Examples:
REM   run.bat
REM   run.bat --simulate petrol
cd /d "%~dp0"
.venv\Scripts\python.exe server.py %*
