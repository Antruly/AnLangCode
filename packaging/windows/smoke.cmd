@echo off
setlocal EnableExtensions
set "ROOT=%~dp0"
set "RC=0"
pushd "%ROOT%" >nul
if errorlevel 1 exit /b 1
echo == AnLangCode smoke: version ==
"%ROOT%anlangc.exe" --version || set "RC=1"
echo == AnLangCode smoke: hello ==
"%ROOT%anlangc.exe" check examples\hello\hello.anl || set "RC=1"
"%ROOT%anlangc.exe" run examples\hello\hello.anl || set "RC=1"
echo == AnLangCode smoke: stdlib ==
"%ROOT%anlangc.exe" run examples\stdlib\demo.anl || set "RC=1"
"%ROOT%anlangc.exe" run tests\win_suite\containers.anl || set "RC=1"
popd
if "%RC%"=="0" (
  echo AnLangCode smoke ok
) else (
  echo AnLangCode smoke failed
)
exit /b %RC%
