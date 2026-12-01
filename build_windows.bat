@echo off
cd /d "%~dp0"
call "%~dp0src\build_windows.bat"
exit /b %ERRORLEVEL%
