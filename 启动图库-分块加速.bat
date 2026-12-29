@echo off
setlocal
set "FEET_SLICED_SAM=1"
title Feet Detector - Gallery Server
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=%USERPROFILE%\anaconda3\python.exe"
if not exist "%PY%" set "PY=python"
set "PATH=%USERPROFILE%\anaconda3;%USERPROFILE%\anaconda3\Library\bin;%USERPROFILE%\anaconda3\Scripts;%PATH%"
"%PY%" launch.py
if errorlevel 1 pause
