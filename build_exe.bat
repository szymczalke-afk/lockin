@echo off
rem Builds the Lockin desktop program into dist\Lockin\Lockin.exe
cd /d "%~dp0"
.venv\Scripts\python -m pip install -q -r requirements.txt pywebview pystray pyinstaller || goto :error
.venv\Scripts\python build_exe.py || goto :error
echo.
echo Lockin.exe is in dist\Lockin. Double-click it, or pin it to the taskbar.
pause
goto :eof
:error
echo Build failed.
pause
