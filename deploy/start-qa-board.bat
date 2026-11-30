@echo off
chcp 65001 >nul
rem qa platform board: web 8899 (for humans)
setlocal
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" exit /b 1
if not exist "logs" mkdir "logs"
".venv\Scripts\python.exe" -m qa serve --port 8899 >> "logs\qa-board.log" 2>&1
