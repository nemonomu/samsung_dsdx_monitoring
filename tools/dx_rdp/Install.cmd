@echo off
setlocal
set "app=%LOCALAPPDATA%\DXMonitorRdp"
set "compiler=%SystemRoot%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
if not exist "%app%" mkdir "%app%"
if not exist "%compiler%" goto error
"%compiler%" /nologo /noconfig /nostdlib+ /codepage:65001 /target:winexe /platform:anycpu /optimize+ /reference:"%SystemRoot%\Microsoft.NET\Framework\v4.0.30319\mscorlib.dll" /reference:"%SystemRoot%\Microsoft.NET\Framework\v4.0.30319\System.dll" /reference:"%SystemRoot%\Microsoft.NET\Framework\v4.0.30319\System.Windows.Forms.dll" /out:"%app%\DxRdp.exe" "%~dp0DxRdp.cs"
if errorlevel 1 goto error
if exist "%~dp0GcpWindowsUser.txt" (
  "%app%\DxRdp.exe" --install "%~dp0GcpWindowsUser.txt"
) else (
  "%app%\DxRdp.exe" --install
)
exit /b %errorlevel%
:error
echo Setup failed. Contact IT to check Windows .NET Framework 4.8.
pause
exit /b 1
