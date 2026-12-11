@echo off
setlocal
if not defined VIRTUAL_ENV goto probe_launcher
"%VIRTUAL_ENV%\Scripts\python.exe" -c "import sys; sys.exit(not (sys.version_info >= (3, 11)))" >nul 2>&1
if not errorlevel 1 goto venv

:probe_launcher
py -3 -c "import sys; sys.exit(not (sys.version_info >= (3, 11)))" >nul 2>&1
if not errorlevel 1 goto launcher
python -c "import sys; sys.exit(not (sys.version_info >= (3, 11)))" >nul 2>&1
if not errorlevel 1 goto python

echo Python 3.11 or later was not found.
echo Install Python from https://www.python.org/downloads/windows/ with Tcl/Tk support.
set "result=1"
goto finish

:venv
"%VIRTUAL_ENV%\Scripts\python.exe" "%~dp0build_app.py" %*
set "result=%errorlevel%"
goto finish

:launcher
py -3 "%~dp0build_app.py" %*
set "result=%errorlevel%"
goto finish

:python
python "%~dp0build_app.py" %*
set "result=%errorlevel%"

:finish
if "%~1"=="" if not "%result%"=="0" pause
exit /b %result%
