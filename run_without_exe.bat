@echo off
:: ============================================================
::  Quick launch WITHOUT building an .exe.
:: ============================================================
set "PY=python"
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"

%PY% -c "import pandas,numpy,scipy,sklearn,openpyxl,customtkinter,requests,PIL" 2>nul
if errorlevel 1 (
  echo [ERROR] Missing libraries. Install them first:
  echo     %PY% -m pip install pandas scikit-learn openpyxl customtkinter requests pillow
  echo.
  pause
  exit /b 1
)

%PY% gui_clusterer.py
if errorlevel 1 (
  echo.
  echo [ERROR] The program crashed. Scroll up to see why.
  pause
)
