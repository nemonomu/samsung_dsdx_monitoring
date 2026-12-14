@echo off
setlocal
set "app=%LOCALAPPDATA%\DXMonitorRdp\DxRdp.exe"
if not exist "%app%" exit /b 0
"%app%" --remove
if errorlevel 1 exit /b 1
del /q "%app%"
