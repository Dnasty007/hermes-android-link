@echo off
cd /d "%~dp0"
title Hermes Android Link
py -3 -u link.py serve
echo.
echo Hermes Android Link stopped.
pause
