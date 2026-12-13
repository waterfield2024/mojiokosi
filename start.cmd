@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0"
call bootstrap.cmd --ensure %*
if errorlevel 1 goto failed
rem Keep setup errors visible, but leave only the GUI on the taskbar.
if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" -X utf8 app.py
) else (
  ".venv\Scripts\python.exe" -X utf8 app.py
)
if not errorlevel 1 exit /b 0

:failed
pause
exit /b 1
