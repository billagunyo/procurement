@echo off
title Procurement Optimizer
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto install
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% --version >nul 2>nul || goto nopython
echo Creating virtual environment...
%PY% -m venv .venv || goto failed

:install
echo Checking packages. The first run can take a few minutes...
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed

:run
echo Starting the app. Close this window to stop it.
".venv\Scripts\python.exe" -m streamlit run app.py --server.showEmailPrompt=false --browser.gatherUsageStats=false || goto failed
exit /b 0

:nopython
echo Python was not found. Install it from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH" during setup.
pause
exit /b 1

:failed
echo Something went wrong. See the messages above.
pause
exit /b 1
