@echo off
setlocal
pushd "%~dp0" || exit /b 1
py -3 -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>&1
if errorlevel 1 (
    echo Install Python 3.8.10 with Python Launcher on Windows 7 SP1.
    echo https://www.python.org/downloads/release/python-3810/
    pause
    popd
    exit /b 1
)
py -3 -E bootstrap.py
set "pfa_result=%ERRORLEVEL%"
if not "%pfa_result%"=="0" pause
popd
exit /b %pfa_result%
