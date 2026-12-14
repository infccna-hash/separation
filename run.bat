@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Separation Laghouat / Aflou

where py >nul 2>nul && (set PY=py -3) || (set PY=python)

if not exist ".venv\Scripts\python.exe" (
  echo Premiere installation, patientez...
  %PY% -m venv .venv
  if errorlevel 1 (
    echo.
    echo Python 3.10 ou plus est necessaire : https://www.python.org/downloads/
    echo Cochez "Add python.exe to PATH" pendant l'installation.
    pause
    exit /b 1
  )
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 ( echo Echec de l'installation des paquets. & pause & exit /b 1 )
)

echo.
echo  Application : http://127.0.0.1:8000
echo  Fermez cette fenetre pour arreter.
echo.
start "" http://127.0.0.1:8000
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
pause
