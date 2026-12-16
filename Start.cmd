@echo off
setlocal
set "NoDefaultCurrentDirectoryInExePath=1"
py -3 -I -S -B -X utf8 -c "import sys, tkinter; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 goto pythonlauncher
python -I -S -B -X utf8 -c "import sys, tkinter; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 goto pythonpath
echo Python 3.10 or newer with Tcl/Tk is required.
echo Install Python for Windows with Tcl/Tk and the Python launcher enabled.
pause
exit /b 1

:pythonlauncher
py -3 -I -S -B -X utf8 "%~dp0main.py"
goto finished

:pythonpath
python -I -S -B -X utf8 "%~dp0main.py"

:finished
if not errorlevel 1 exit /b 0
echo The wardrobe could not start. See the error above.
pause
exit /b 1
