@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "TCL_LIBRARY="
set "TK_LIBRARY="
set "PATH=%~dp0bin;%PATH%"
if not exist ".venv\Scripts\python.exe" (
    echo Сначала запустите Setup.cmd.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -B -E -s -X utf8 app\results.py --open
if not errorlevel 1 exit /b 0
:fail
pause
exit /b 1
