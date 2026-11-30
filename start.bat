@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
setlocal
cd /d "%~dp0"

rem Locate the bundled Python (portable package). Fall back to system python.
set "PY=%~dp0..\runtime\python\python.exe"
if not exist "%PY%" set "PY=%~dp0runtime\python\python.exe"
if not exist "%PY%" set "PY=python"

rem pywin32 DLLs need to be on PATH when running from the bundled runtime.
if exist "%~dp0..\runtime\python\Lib\site-packages\pywin32_system32" set "PATH=%~dp0..\runtime\python\Lib\site-packages\pywin32_system32;%PATH%"
if exist "%~dp0runtime\python\Lib\site-packages\pywin32_system32" set "PATH=%~dp0runtime\python\Lib\site-packages\pywin32_system32;%PATH%"

echo ============================================
echo  Payment screenshot console + bridge server
echo  Keep this window open while receiving files
echo ============================================
echo  Console: http://127.0.0.1:8765/
echo  The browser will open automatically in a moment.
echo.
"%PY%" -u bridge_server.py
echo.
echo Server stopped. Press any key to close this window.
pause >nul
