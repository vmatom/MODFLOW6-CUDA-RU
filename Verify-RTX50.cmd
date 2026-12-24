@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "TCL_LIBRARY="
set "TK_LIBRARY="
if not exist ".venv\Scripts\python.exe" (
    echo Сначала запустите Start.cmd.
    goto fail
)
".venv\Scripts\python.exe" -B -E -s -X utf8 tests\verify_rtx50.py
if errorlevel 1 goto fail
if /i not "%~1"=="--no-pause" pause
exit /b 0
:fail
echo Проверка RTX 50 не пройдена.
if /i not "%~1"=="--no-pause" pause
exit /b 1
