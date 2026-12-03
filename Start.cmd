@echo off
setlocal
pushd "%~dp0" || exit /b 1
py -3.8 app.py
if errorlevel 1 (
    echo.
    echo Project File Assistant needs Python 3.8 and the dependencies in requirements.txt.
    echo See README.md for installation instructions.
    pause
)
popd
