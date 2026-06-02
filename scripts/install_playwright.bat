@echo off
cd /d "%~dp0\.."
if not exist ".venv\Scripts\python.exe" (
  echo [错误] 未找到 .venv，请先在项目根目录执行: python -m venv .venv
  exit /b 1
)
echo Installing playwright package...
.venv\Scripts\pip.exe install playwright
echo Installing Chromium for Playwright...
.venv\Scripts\python.exe -m playwright install chromium
echo Done. You can use QR login at http://127.0.0.1:9090/login
