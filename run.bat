@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0"

rem Pause after showing help when launched by double-click (no arguments),
rem otherwise the window closes instantly.
set "NOARGS="
if "%~1"=="" set "NOARGS=1"

rem Pick a working Python: local venv first, then installed Python, then py launcher.
set "PY="
set "PYARGS="
if exist "%~dp0.venv\Scripts\python.exe" (
    set "PY=%~dp0.venv\Scripts\python.exe"
    goto :run
)
for %%D in (
    "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    "C:\Python313\python.exe"
    "C:\Python312\python.exe"
) do (
    if not defined PY if exist %%D set "PY=%%D"
)
if defined PY goto :run

py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 (
    set "PY=py"
    set "PYARGS=-3"
    goto :run
)
set "PY=python"

:run
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
"%PY%" %PYARGS% -m shixiseng %*
set "CODE=%ERRORLEVEL%"
popd
if not "%CODE%"=="0" pause
if defined NOARGS pause
endlocal & exit /b %CODE%
