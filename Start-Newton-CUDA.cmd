@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "MF6_NEWTON_ASSEMBLY=1"
set "MF6_WET_ASSEMBLY=1"
set "MF6_NEWTON_REUSE=1"
set "MF6_NEWTON_GRAPH=1"
set "MF6_AUDIT_NEWTON=0"
set "MF6_AUDIT_WET=0"
call "%~dp0Start.cmd" %*
exit /b %errorlevel%
