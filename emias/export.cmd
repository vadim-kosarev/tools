@echo off
chcp 65001 >nul
set "PY=C:\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"
if "%~1"=="" (
    "%PY%" "%~dp0export.py" all
) else (
    "%PY%" "%~dp0export.py" %*
)
pause
