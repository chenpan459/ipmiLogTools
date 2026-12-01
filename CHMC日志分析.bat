@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
if exist "src\dist\CHMC日志分析\CHMC日志分析.exe" (
  start "" "src\dist\CHMC日志分析\CHMC日志分析.exe"
  exit /b 0
)
if exist "src\build\chmc_ops\CHMC日志分析.exe" (
  where py >nul 2>&1 && py -3 "src\win_msg.py" build-stub && pause && exit /b 1
  where python >nul 2>&1 && python "src\win_msg.py" build-stub && pause && exit /b 1
  echo src\build\chmc_ops\CHMC日志分析.exe is an incomplete build file.
  echo Run build_windows.bat, then run src\dist\CHMC日志分析\CHMC日志分析.exe
  pause
  exit /b 1
)
where pythonw >nul 2>&1 && start "" pythonw src\chmc_ops.py && exit /b 0
where pyw >nul 2>&1 && start "" pyw -3 src\chmc_ops.py && exit /b 0
where python >nul 2>&1 && start "" python src\chmc_ops.py && exit /b 0
where py >nul 2>&1 && py -3 "src\win_msg.py" no-runtime && pause && exit /b 1
echo Python was not found, and the packaged program is missing.
echo Run build_windows.bat, then run this file again.
pause
