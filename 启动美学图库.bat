@echo off
setlocal
chcp 65001 >nul
title Feet Detector · Atelier Studio 美学图库
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=%USERPROFILE%\anaconda3\python.exe"
if not exist "%PY%" set "PY=python"
set "PATH=%USERPROFILE%\anaconda3;%USERPROFILE%\anaconda3\Library\bin;%USERPROFILE%\anaconda3\Scripts;%PATH%"
"%PY%" studio_server.py
if errorlevel 1 pause
