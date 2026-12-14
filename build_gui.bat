@echo off
setlocal enabledelayedexpansion
:: ============================================================
::  Build SEO_Query_Clusterer.exe (Windows, no admin rights needed)
::  Keep this file next to gui_clusterer.py, group_queries.py, ai_engine.py
::  Optional flags:
::    --with-model   bundle local ./embed_model and model2vec (offline embeddings)
::    --no-pause     skip pause at the end (for automated builds)
:: ============================================================

set "WITH_MODEL=0"
set "NO_PAUSE=0"
for %%A in (%*) do (
  if /I "%%~A"=="--with-model" set "WITH_MODEL=1"
  if /I "%%~A"=="--no-pause" set "NO_PAUSE=1"
)

set "PY=python"
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"

:: --- 1) Check that THIS python has all required libraries ---
%PY% -c "import pandas,numpy,scipy,sklearn,openpyxl,customtkinter,requests,PIL" 2>nul
if errorlevel 1 (
  echo [ERROR] Missing libraries in the current python.
  echo Install them with THIS SAME python:
  echo     %PY% -m pip install -r requirements.txt
  echo.
  if "%NO_PAUSE%"=="0" pause
  exit /b 1
)

%PY% -c "import PyInstaller" 2>nul
if errorlevel 1 (
  echo [ERROR] PyInstaller is not installed. Run:
  echo     %PY% -m pip install pyinstaller
  echo.
  if "%NO_PAUSE%"=="0" pause
  exit /b 1
)

:: --- 2) Optional extras: only added if present / requested ---
:: NOTE: ai_config.json and search_console_config.json are deliberately NOT bundled -
:: they may contain API keys or OAuth tokens, and the app creates them next to the .exe.
set EXTRA=
%PY% -c "import pymorphy3" 2>nul
if not errorlevel 1 set EXTRA=!EXTRA! --collect-all pymorphy3 --collect-all pymorphy3_dicts_ru --collect-all dawg_python

if "%WITH_MODEL%"=="1" (
  %PY% -c "import model2vec" 2>nul
  if not errorlevel 1 set EXTRA=!EXTRA! --collect-all model2vec
  if exist "embed_model" set EXTRA=!EXTRA! --add-data "embed_model;embed_model"
)

if exist "logo.png" set EXTRA=!EXTRA! --add-data "logo.png;."
if exist "banner.png" set EXTRA=!EXTRA! --add-data "banner.png;."
if exist "app_icon.png" set EXTRA=!EXTRA! --add-data "app_icon.png;."
if exist "app_icon.ico" set EXTRA=!EXTRA! --add-data "app_icon.ico;." --icon "app_icon.ico"

:: --- 3) Build with the SAME python ---
%PY% -m PyInstaller --noconfirm --clean --windowed --name "SEO_Query_Clusterer" ^
    --collect-all customtkinter ^
    --collect-all pandas ^
    --collect-all numpy ^
    --collect-all scipy ^
    --collect-all sklearn ^
    --collect-all openpyxl ^
    --collect-all requests ^
    --collect-all PIL ^
    --hidden-import group_queries ^
    --hidden-import ai_engine ^
    --hidden-import search_console ^
    --hidden-import webmaster_index ^
    !EXTRA! ^
    gui_clusterer.py

if errorlevel 1 (
  echo.
  echo [ERROR] Build failed. Scroll up in this window to see why.
  if "%NO_PAUSE%"=="0" pause
  exit /b 1
)

echo.
echo Done. Your program is here:
echo     dist\SEO_Query_Clusterer\SEO_Query_Clusterer.exe
if "%NO_PAUSE%"=="0" pause
