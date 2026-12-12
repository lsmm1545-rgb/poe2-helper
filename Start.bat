@echo off
rem PoE2 build helper - starts with the Python that ships in the "python" folder (nothing to install).
rem It asks for administrator rights: the game runs as administrator, and without the same rights
rem the helper's hotkeys (Ctrl+Alt, F9/F10) cannot be seen. Saying "No" still starts it, without hotkeys.
rem launcher.py first fetches a newer version of the helper if one was published, then starts it.
rem Messages go to data\app.log and data\update.log. To stop it: the button at the top right of the helper page.
cd /d "%~dp0"
if not exist "python\pythonw.exe" (
  echo  The "python" folder is missing. Please unzip the whole archive first, then run Start.bat again.
  pause
  exit /b 1
)
net session >nul 2>&1
if not errorlevel 1 goto :run
if "%~1"=="--elevated" goto :run
powershell -NoProfile -Command "try { Start-Process -FilePath '%~f0' -ArgumentList '--elevated' -Verb RunAs -ErrorAction Stop; exit 0 } catch { exit 1 }"
if not errorlevel 1 exit /b 0

:run
start "" "python\pythonw.exe" launcher.py
exit /b 0
