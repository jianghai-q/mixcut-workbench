@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"
title 混剪工作台

rem 已经在跑就只打开页面，避免两个服务同时写同一份数据
if exist .port (
  set /p PORT=<.port
  netstat -ano | findstr /c:":!PORT! " | findstr /c:"LISTENING" >nul
  if not errorlevel 1 (
    echo 工作台已经在 http://127.0.0.1:!PORT!/ 运行，直接打开页面。
    start "" "http://127.0.0.1:!PORT!/"
    exit /b 0
  )
)

rem 优先用装了依赖的虚拟环境；没有就用系统 python
set "PY=C:\Users\Administrator\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
if not exist "%PY%" (
  where python >nul 2>nul
  if errorlevel 1 (
    echo [错误] 没找到 Python。请先安装 Python，再执行 pip install -r requirements.txt
    pause
    exit /b 1
  )
  set "PY=python"
)

echo 正在启动混剪工作台，浏览器会自动打开…
echo 关闭这个窗口或按 Ctrl+C 即可停止服务。
echo.
"%PY%" server.py --open

echo.
echo 服务已停止，按任意键关闭窗口。
pause >nul
exit /b 0
