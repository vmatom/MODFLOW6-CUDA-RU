@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if not exist "src\ModelMuse\ModelMuse_GPU.dproj" (
  echo Prepare the ModelMuse 5.5 sources first. See README.md.
  exit /b 1
)
if not "%~1"=="" set "RSVARS=%~f1"
if not defined RSVARS if defined BDS set "RSVARS=%BDS%\bin\rsvars.bat"
for %%V in (37.0 23.0) do (
  if not defined RSVARS if exist "%ProgramFiles(x86)%\Embarcadero\Studio\%%V\bin\rsvars.bat" set "RSVARS=%ProgramFiles(x86)%\Embarcadero\Studio\%%V\bin\rsvars.bat"
  if not defined RSVARS if exist "%ProgramFiles%\Embarcadero\Studio\%%V\bin\rsvars.bat" set "RSVARS=%ProgramFiles%\Embarcadero\Studio\%%V\bin\rsvars.bat"
)
if not defined RSVARS goto missing
if not exist "%RSVARS%" goto missing
call "%RSVARS%"
if not exist "%BDS%\bin\CodeGear.Delphi.Targets" goto missing
if not exist "%BDS%\bin\dcc64.exe" if not exist "%BDS%\bin64\dcc64.exe" goto missing
where msbuild.exe >nul 2>&1 || goto missing
if not exist bin mkdir bin
echo Building ModelMuse GPU for Windows x64...
msbuild.exe "src\ModelMuse\ModelMuse_GPU.dproj" /t:Build /p:Config=Release /p:Platform=Win64 /v:minimal /nologo
if errorlevel 1 exit /b 1
python -B tools\check_win64.py --gui-only
if errorlevel 1 exit /b 1
echo Built bin\ModelMuse_GPU.exe
popd
exit /b 0

:missing
echo Delphi Win64 and MSBuild are required. See README.md.
echo You can pass the full path to rsvars.bat as the first argument.
exit /b 2
