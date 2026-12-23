@echo off
chcp 65001 >nul
setlocal EnableExtensions DisableDelayedExpansion
if not defined MF6_DOWNLOADS set "MF6_DOWNLOADS=%LOCALAPPDATA%\MODFLOW6-CUDA\downloads"
if not exist ".bootstrap\" mkdir ".bootstrap" 2>nul
if not exist ".bootstrap\" exit /b 1
call :prepare 9>".bootstrap\setup.lock"
if errorlevel 1 goto fail
exit /b 0

:prepare
set "MF6_PY=.venv\Scripts\python.exe"
if exist "%MF6_PY%" goto run
echo [1/5] Подготовка локального окружения Python 3.11...
echo Первая установка требует около 3,06 ГБ трафика. После прерывания повторите запуск.
if not exist "%MF6_DOWNLOADS%\" mkdir "%MF6_DOWNLOADS%" || exit /b 1
set "MF6_ARCHIVE=%MF6_DOWNLOADS%\python.tar.gz"
set "MF6_PY=.bootstrap\python\python.exe"
if not exist "%MF6_ARCHIVE%" goto download
call :verify
if not errorlevel 1 goto extract
:download
if "%MF6_OFFLINE%"=="1" exit /b 1
set "MF6_PART=%MF6_ARCHIVE%.%RANDOM%-%RANDOM%.part"
"%SystemRoot%\System32\curl.exe" --disable --fail --location --proto "=https" --proto-redir "=https" --connect-timeout 25 --retry 2 --speed-time 120 --speed-limit 512 --progress-bar --output "%MF6_PART%" "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.11.18%%2B20261215-x86_64-pc-windows-msvc-install_only.tar.gz" || exit /b 1
set "MF6_ARCHIVE=%MF6_PART%"
call :verify || exit /b 1
set "MF6_ARCHIVE=%MF6_DOWNLOADS%\python.tar.gz"
move /y "%MF6_PART%" "%MF6_ARCHIVE%" >nul || exit /b 1
:extract
"%SystemRoot%\System32\tar.exe" -xzf "%MF6_ARCHIVE%" -C ".bootstrap" || exit /b 1
"%MF6_PY%" -I -B -X utf8 -m venv .venv || exit /b 1
set "MF6_PY=.venv\Scripts\python.exe"
:run
"%MF6_PY%" -I -B -X utf8 tools\bootstrap.py
exit /b %ERRORLEVEL%

:verify
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $pin=(Get-Content -LiteralPath 'tools/downloads.json' -Raw | ConvertFrom-Json).'python.tar.gz'; $sha=[Security.Cryptography.SHA256]::Create(); $file=[IO.File]::OpenRead($env:MF6_ARCHIVE); try { $hash=[BitConverter]::ToString($sha.ComputeHash($file)).Replace('-','') } finally { $file.Dispose(); $sha.Dispose() }; if ($hash -ne $pin.sha256) { Write-Host 'Не совпадает SHA-256 архива Python'; exit 1 }"
exit /b %ERRORLEVEL%

:fail
echo Установка не завершена. Проверьте ошибку выше, интернет, свободное место и .bootstrap\install.log.
echo Дождитесь завершения другой установки и повторите запуск Start.cmd.
exit /b 1
