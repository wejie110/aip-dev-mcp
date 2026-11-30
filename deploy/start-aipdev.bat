@echo off
chcp 65001 >nul
rem aip-dev-mcp: 6 dev tools, HTTP 8901 (Hermes and teammates' agents both connect as clients)
setlocal
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" exit /b 1
if not exist "logs" mkdir "logs"
rem Oracle Instant Client is required by thick mode (thin does not support the old server)
set ORACLE_CLIENT_LIB_DIR=D:\oracle-instantclient\instantclient_19_28
rem -X utf8 is mandatory: config.yaml is UTF-8 while Windows console defaults to GBK
".venv\Scripts\python.exe" -X utf8 server.py --transport streamable-http --port 8901 >> "logs\aipdev-mcp.log" 2>&1
