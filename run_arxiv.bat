@echo off
chcp 65001 >nul
setlocal
title ArXiv Daily Paper Search
cd /d "%~dp0"
python daily_paper.py
echo.
echo Done. Press any key to close this window.
pause >nul
endlocal
