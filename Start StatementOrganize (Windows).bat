@echo off
title StatementOrganize
cd /d "%~dp0"

rem Use the newest installed Python (the py launcher picks it); newer versions start faster.
set "PY="
where py >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    where python >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo Python isn't installed. Get the latest version from https://www.python.org/downloads/
    echo During install, tick "Add python.exe to PATH". Then run this again.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo First-time setup: installing what the app needs. This takes a minute...
    %PY% -m venv .venv || goto :error
    ".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
    ".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt || goto :error
)

rem Skip Streamlit's one-time "enter your email" question
if not exist "%USERPROFILE%\.streamlit\credentials.toml" (
    if not exist "%USERPROFILE%\.streamlit" mkdir "%USERPROFILE%\.streamlit"
    > "%USERPROFILE%\.streamlit\credentials.toml" (
        echo [general]
        echo email = ""
    )
)

echo Starting StatementOrganize. It will open in your browser.
echo Keep this window open while you use the app. Close it when you're done.
".venv\Scripts\python.exe" -m streamlit run app.py
exit /b 0

:error
echo.
echo Setup failed. Delete the .venv folder and try again.
pause
exit /b 1
