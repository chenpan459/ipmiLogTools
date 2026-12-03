@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY (
  where python >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo Python 3.10+ was not found.
  echo Install it from https://www.python.org/downloads/
  echo Enable "tcl/tk and IDLE" and "Add python.exe to PATH".
  pause
  exit /b 1
)

echo Using %PY%
%PY% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
  %PY% "%~dp0winutil\win_msg.py" old-python
  pause
  exit /b 1
)
%PY% -c "import tkinter"
if errorlevel 1 (
  %PY% "%~dp0winutil\win_msg.py" no-tk
  pause
  exit /b 1
)

echo Installing PyInstaller and paramiko ...
%PY% -m pip install --upgrade "pyinstaller>=6.3,<7" "paramiko>=3,<5"
if errorlevel 1 (
  %PY% "%~dp0winutil\win_msg.py" pip-fail
  pause
  exit /b 1
)

if exist "%~dp0build" rmdir /s /q "%~dp0build"
set "OUT=%~dp0..\release"
if exist "%OUT%\CHMC日志分析.exe" (
  del /f /q "%OUT%\CHMC日志分析.exe"
  if exist "%OUT%\CHMC日志分析.exe" (
    %PY% "%~dp0winutil\win_msg.py" exe-busy
    pause
    exit /b 1
  )
)
if exist "%OUT%" rmdir /s /q "%OUT%"
if exist "%~dp0platform" rmdir /s /q "%~dp0platform"

%PY% "%~dp0winutil\win_msg.py" packaging
%PY% -m PyInstaller --noconfirm --clean "%~dp0chmc_ops.spec"
if errorlevel 1 (
  %PY% "%~dp0winutil\win_msg.py" package-fail
  pause
  exit /b 1
)

set "OUT=%~dp0..\release"
if not exist "%OUT%\CHMC日志分析.exe" (
  %PY% "%~dp0winutil\win_msg.py" no-exe
  echo %OUT%\CHMC日志分析.exe
  pause
  exit /b 1
)

if exist "%~dp0build" rmdir /s /q "%~dp0build"

echo.
echo Built one file:
echo %OUT%\CHMC日志分析.exe
echo.
%PY% "%~dp0winutil\win_msg.py" ok "%OUT%\CHMC日志分析.exe"
pause
exit /b 0
