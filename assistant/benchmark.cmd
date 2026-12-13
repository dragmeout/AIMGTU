@echo off
setlocal
cd /d "%~dp0"
if not exist "runtime\python\python.exe" (
  echo Run setup.cmd first or unpack the full Windows kit.
  pause
  exit /b 1
)
"runtime\python\python.exe" -X utf8 "tools\nosov_benchmark.py" %*
set "result=%errorlevel%"
echo.
echo Report: reports\nosov.json
pause
exit /b %result%
