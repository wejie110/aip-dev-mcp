@echo off
chcp 65001 >nul
rem qa platform MCP: 6 registration tools, HTTP 8900 (for teammates' agents)
setlocal
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" exit /b 1
if not exist "logs" mkdir "logs"
".venv\Scripts\python.exe" -m qa mcp --port 8900 >> "logs\qa-mcp.log" 2>&1
