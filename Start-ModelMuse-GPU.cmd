@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
if not defined MF6_DOWNLOADS set "MF6_DOWNLOADS=%LOCALAPPDATA%\MODFLOW6-CUDA\downloads"
call Start.cmd --setup-only
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -I -B -X utf8 modelmuse\build.py
if errorlevel 1 goto fail
if /i "%~1"=="--setup-only" exit /b 0
if /i "%~1"=="--list-devices" (
    "modelmuse\mf6.exe" --list-devices
    if errorlevel 1 exit /b 1
    exit /b 0
)
if "%~1"=="" (
    start "" "%~dp0modelmuse\ModelMuse-GPU.exe"
) else (
    start "" "%~dp0modelmuse\ModelMuse-GPU.exe" "%~f1"
)
if not errorlevel 1 exit /b 0
:fail
echo ModelMuse GPU setup failed. See .bootstrap\install.log and the messages above.
if /i not "%~1"=="--setup-only" pause
exit /b 1
