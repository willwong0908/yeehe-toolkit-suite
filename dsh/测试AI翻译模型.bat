@echo off
setlocal
chcp 65001 >nul
python -X utf8 "%~dp0translation_preview.py" --data-dir "%~dp0..\outputs\model-native-qa"
if errorlevel 1 pause
