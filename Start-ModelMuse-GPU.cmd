@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "GUI=%~dp0modelmuse-gpu\bin\ModelMuse_GPU.exe"
if not exist "%GUI%" set "GUI=%LOCALAPPDATA%\Programs\ModelMuse GPU\bin\ModelMuse_GPU.exe"
if not exist "%GUI%" (
  echo Install ModelMuse GPU x64 or use its Start menu shortcut for a custom directory.
  echo https://github.com/vmatom/MODFLOW6-CUDA-RU/releases/tag/modelmuse-gpu-5.5-preview.1
  exit /b 1
)
if /i "%~1"=="--list-devices" (
  for %%G in ("%GUI%") do "%%~dpG..\gpu\solver\mf6.exe" --list-devices
  exit /b
)
if "%~1"=="" (
  start "" "%GUI%"
) else (
  start "" "%GUI%" "%~f1"
)
