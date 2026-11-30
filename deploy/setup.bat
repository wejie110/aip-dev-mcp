@echo off
chcp 65001 >nul
rem Windows：建虚拟环境 + 装依赖（在目标机器上跑一次）
setlocal
cd /d "%~dp0.."

where python >nul 2>nul
if errorlevel 1 (
  echo 找不到 python，请先装 Python 3.9+ 并加入 PATH
  exit /b 1
)

python -m venv .venv
if errorlevel 1 (
  echo 建虚拟环境失败
  exit /b 1
)

".venv\Scripts\python.exe" -m pip install -U pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo 装依赖失败，检查网络或 pip 源
  exit /b 1
)

echo.
echo 环境就绪：%CD%\.venv
echo 下一步：双击 deploy\run.bat