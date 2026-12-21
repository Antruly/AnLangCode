@echo off
setlocal EnableExtensions
set "SRC=%~dp0"
if "%1"=="" (
  set "DEST=%LOCALAPPDATA%\AnLangCode"
) else (
  set "DEST=%~1"
)
if "%DEST%"=="" (
  echo install.cmd: empty installation directory
  exit /b 2
)
if not exist "%DEST%" mkdir "%DEST%"
if errorlevel 1 (
  echo install.cmd: cannot create "%DEST%"
  exit /b 1
)
xcopy "%SRC%*" "%DEST%\" /E /I /Y /Q >nul
if errorlevel 1 (
  echo install.cmd: copy failed
  exit /b 1
)
echo Installed AnLangCode to "%DEST%"
echo Run "%DEST%\anlangc.exe --version" or add "%DEST%" to PATH.
exit /b 0
