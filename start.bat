@echo off
title MediTriage-MAS
cd /d "%~dp0"
python run.py
if errorlevel 1 (
  echo.
  echo Python 3.10+ is required. Download it from https://www.python.org/downloads/
  pause
)
