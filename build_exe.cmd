@echo off
rem Builds Grympha.exe, a small starter for launcher.py, into this folder.
rem Needs Python 3.11 and internet once (PyInstaller goes into a temporary build folder, not into .venv).
setlocal
cd /d "%~dp0"
set "B=%TEMP%\grympha-exe-build"
py -3.11 -m venv "%B%" || goto fail
"%B%\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check pyinstaller || goto fail
"%B%\Scripts\pyinstaller.exe" --noconfirm --clean --onefile --windowed --name Grympha ^
  --icon "%~dp0launcher_icon.ico" --distpath "%~dp0." --workpath "%B%\work" --specpath "%B%" "%~dp0grympha_exe.py" || goto fail
echo.
echo Built Grympha.exe in %~dp0
exit /b 0
:fail
echo.
echo Build failed. Nothing in the bot folder was changed except possibly Grympha.exe.
pause
exit /b 1
