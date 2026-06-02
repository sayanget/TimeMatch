@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 劳务核对 - 本地服务

echo ========================================
echo   劳务考勤核对中台 - 一键启动
echo ========================================
echo.

where python >nul 2>&1
if errorlevel 1 (
  echo [错误] 未找到 Python。请安装 Python 3.10 及以上，并勾选「Add to PATH」
  pause
  exit /b 1
)

if not exist ".env" (
  if exist ".env.example" (
    echo [提示] 首次运行：已从 .env.example 创建 .env
    copy /y ".env.example" ".env" >nul
  )
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/2] 首次运行：创建虚拟环境并安装依赖，请稍候...
  python -m venv .venv
  if errorlevel 1 (
    echo [错误] 创建虚拟环境失败
    pause
    exit /b 1
  )
  .venv\Scripts\python.exe -m pip install -q -U pip
  .venv\Scripts\pip install -r requirements.txt
  if errorlevel 1 (
    echo [错误] 依赖安装失败，请检查网络或 requirements.txt
    pause
    exit /b 1
  )
  echo [完成] 环境已就绪
) else (
  echo [就绪] 使用已有虚拟环境 .venv
)

echo.
echo [2/2] 正在启动服务（监听 0.0.0.0，局域网设备可用本机 IP 访问）...
echo       本窗口关闭后服务即停止
echo       若其他设备无法连接，请在「Windows 防火墙」中放行 TCP 9090
echo.

set APP_HOST=0.0.0.0
.venv\Scripts\python.exe scripts\run_dev.py
if errorlevel 1 (
  echo.
  echo [错误] 服务异常退出
  pause
  exit /b 1
)
pause
