@echo off
setlocal
chcp 65001 >nul
python -X utf8 "%~dp0launch.py" %*
if errorlevel 1 pause
