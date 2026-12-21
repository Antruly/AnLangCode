@echo off
setlocal EnableExtensions
set "SHARE=\\host.lan\Data\win_packaging"
set "OUT=\\host.lan\Data\win_packaging_out.txt"
set "ZIP=anlangc-0.1.0-windows-x86_64.zip"
set "STEM=anlangc-0.1.0-windows-x86_64"
set "DEST=C:\win_packaging"
if exist "%DEST%" rmdir /s /q "%DEST%"
mkdir "%DEST%"
echo == WIN PACKAGING START == > "%OUT%"
ver >> "%OUT%" 2>&1
echo == COPY == >> "%OUT%"
copy /Y "%SHARE%\%ZIP%" "%DEST%\%ZIP%" >> "%OUT%" 2>&1
copy /Y "%SHARE%\%ZIP%.sha256" "%DEST%\%ZIP%.sha256" >> "%OUT%" 2>&1
copy /Y "%SHARE%\%STEM%.manifest.json" "%DEST%\%STEM%.manifest.json" >> "%OUT%" 2>&1
cd /d "%DEST%"
echo == SHA256_FILE == >> "%OUT%"
type "%ZIP%.sha256" >> "%OUT%" 2>&1
echo == SHA256_CERTUTIL == >> "%OUT%"
certutil -hashfile "%ZIP%" SHA256 >> "%OUT%" 2>&1
echo CERTUTIL_RC=%errorlevel% >> "%OUT%"
echo == EXTRACT == >> "%OUT%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Force -Path '%DEST%\%ZIP%' -DestinationPath '%DEST%\extracted'" >> "%OUT%" 2>&1
echo EXTRACT_RC=%errorlevel% >> "%OUT%"
set "PKG=%DEST%\extracted"
cd /d "%PKG%"
echo == FILES == >> "%OUT%"
dir /b >> "%OUT%" 2>&1
echo == VERSION == >> "%OUT%"
anlangc.exe --version >> "%OUT%" 2>&1
echo VERSION_RC=%errorlevel% >> "%OUT%"
echo == HELLO == >> "%OUT%"
anlangc.exe run examples\hello\hello.anl >> "%OUT%" 2>&1
echo HELLO_RC=%errorlevel% >> "%OUT%"
echo == STDLIB_DEMO == >> "%OUT%"
anlangc.exe run examples\stdlib\demo.anl >> "%OUT%" 2>&1
echo STDLIB_DEMO_RC=%errorlevel% >> "%OUT%"
echo == STDLIB_SMOKE == >> "%OUT%"
anlangc.exe run tests\win_suite\containers.anl >> "%OUT%" 2>&1
echo STDLIB_SMOKE_RC=%errorlevel% >> "%OUT%"
echo == SMOKE_CMD == >> "%OUT%"
call smoke.cmd >> "%OUT%" 2>&1
echo SMOKE_CMD_RC=%errorlevel% >> "%OUT%"
echo == INSTALL == >> "%OUT%"
if exist C:\anlang-installed rmdir /s /q C:\anlang-installed
call install.cmd C:\anlang-installed >> "%OUT%" 2>&1
echo INSTALL_RC=%errorlevel% >> "%OUT%"
C:\anlang-installed\anlangc.exe --version >> "%OUT%" 2>&1
echo INSTALLED_VERSION_RC=%errorlevel% >> "%OUT%"
C:\anlang-installed\anlangc.exe run C:\anlang-installed\examples\hello\hello.anl >> "%OUT%" 2>&1
echo INSTALLED_HELLO_RC=%errorlevel% >> "%OUT%"
echo == MANIFEST_CHECK == >> "%OUT%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$root='%PKG%'; $m=Get-Content -Raw (Join-Path $root 'manifest.json') | ConvertFrom-Json; $bad=0; foreach($f in $m.files){ $p=Join-Path $root ($f.path -replace '/','\'); if(!(Test-Path -LiteralPath $p)){ Write-Output ('MISSING ' + $f.path); $bad++; continue }; $h=(Get-FileHash -Algorithm SHA256 -LiteralPath $p).Hash.ToLower(); if($h -ne $f.sha256){ Write-Output ('MISMATCH ' + $f.path); $bad++ } }; Write-Output ('FILES_CHECKED=' + $m.files.Count + ' BAD=' + $bad); if($bad -ne 0){ exit 1 }" >> "%OUT%" 2>&1
echo MANIFEST_CHECK_RC=%errorlevel% >> "%OUT%"
echo == UNINSTALL == >> "%OUT%"
call uninstall.cmd C:\anlang-installed >> "%OUT%" 2>&1
echo UNINSTALL_RC=%errorlevel% >> "%OUT%"
if exist C:\anlang-installed (echo UNINSTALL_LEFT_BEHIND >> "%OUT%") else (echo UNINSTALL_CLEAN >> "%OUT%")
echo == END WIN PACKAGING == >> "%OUT%"
(
  echo == AnLangCode Windows distribution package ==
  ver
  echo == SHA256 sidecar ==
  type "%DEST%\%ZIP%.sha256"
  certutil -hashfile "%DEST%\%ZIP%" SHA256 | findstr /V /C:"CertUtil"
  echo == Extracted package ==
  cd /d "%PKG%"
  echo == anlangc.exe --version ==
  anlangc.exe --version
  echo == hello ==
  anlangc.exe run examples\hello\hello.anl
  echo == stdlib demo ==
  anlangc.exe run examples\stdlib\demo.anl
  echo == stdlib smoke (containers) ==
  anlangc.exe run tests\win_suite\containers.anl | findstr /C:"containers-ok"
  echo == manifest hash check ==
  findstr /C:"FILES_CHECKED=" "%OUT%"
  echo == smoke.cmd ==
  findstr /C:"AnLangCode smoke ok" "%OUT%"
  echo == install.cmd ==
  findstr /C:"Installed AnLangCode" "%OUT%"
  findstr /C:"INSTALLED_HELLO_RC=" "%OUT%"
  findstr /C:"UNINSTALL_CLEAN" "%OUT%"
) > "%DEST%\screen.txt"
start "win packaging" /max cmd /k "title AnLangCode win packaging & mode con: cols=132 lines=60 & type C:\win_packaging\screen.txt & echo == WIN PACKAGING SCREENSHOT == & timeout /t 600 /nobreak"
exit /b 0
