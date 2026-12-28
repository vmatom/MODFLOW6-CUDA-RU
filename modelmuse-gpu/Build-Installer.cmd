@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
python -B tools\check_win64.py
if errorlevel 1 exit /b 1
set "ISCC=%~1"
if not defined ISCC for %%I in (ISCC.exe) do set "ISCC=%%~$PATH:I"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 7\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe"
if not defined ISCC (
  echo Pass the path to ISCC.exe from Inno Setup 7 as the first argument.
  exit /b 2
)
"%ISCC%" "installer\ModelMuse_GPU_x64.iss"
if errorlevel 1 exit /b 1
echo Built dist\ModelMuse_GPU_5.5_Setup_x64.exe
popd
exit /b 0
