@echo off
setlocal EnableExtensions
if "%1"=="" (
  set "DEST=%LOCALAPPDATA%\AnLangCode"
) else (
  set "DEST=%~1"
)
if "%DEST%"=="" (
  echo uninstall.cmd: empty installation directory
  exit /b 2
)
if not exist "%DEST%" (
  echo uninstall.cmd: not installed: "%DEST%"
  exit /b 0
)
if not exist "%DEST%\anlangc.exe" (
  echo uninstall.cmd: refusing to remove "%DEST%" because anlangc.exe is missing
  exit /b 1
)
rmdir /s /q "%DEST%"
if exist "%DEST%" (
  echo uninstall.cmd: failed to remove "%DEST%"
  exit /b 1
)
echo Removed "%DEST%"
exit /b 0
