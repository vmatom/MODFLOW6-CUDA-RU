@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "TCL_LIBRARY="
set "TK_LIBRARY="
set "MF6_REPAIR="
for %%A in ("%~1" "%~2") do (
    if /i "%%~A"=="--cu128" set "MF6_CUDA=cu128"
    if /i "%%~A"=="--cu121" set "MF6_CUDA=cu121"
)
if /i "%~1"=="--repair" set "MF6_REPAIR=1"
if /i "%~1"=="--manual" goto ready
call tools\ensure.cmd
if errorlevel 1 goto fail
if /i "%~1"=="--setup-only" exit /b 0
:ready
set "PATH=%~dp0bin;%PATH%"
if not exist ".venv\Scripts\pythonw.exe" goto fail
start "" "%~dp0.venv\Scripts\pythonw.exe" -B -E -s -X utf8 "%~dp0app\launch.py"
if not errorlevel 1 exit /b 0
:fail
if /i "%~1"=="--setup-only" exit /b 1
pause
exit /b 1
