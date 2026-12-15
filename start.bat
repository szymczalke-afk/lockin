@echo off
rem Lockin: one-command start. Creates a venv on first run, then opens the browser.
cd /d "%~dp0"
if not exist .venv (
  echo First run: setting up Python environment...
  python -m venv .venv || goto :error
  .venv\Scripts\python -m pip install -q -r requirements.txt || goto :error
)
set PORT=8765
if exist .env for /f "usebackq eol=# tokens=1,* delims==" %%a in (".env") do if "%%a"=="PORT" set PORT=%%b
start "" http://127.0.0.1:%PORT%
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port %PORT%
goto :eof
:error
echo Setup failed. Is Python 3.11+ installed and on PATH?
pause
