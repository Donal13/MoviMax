@echo off
rem Starts MoviMax. The first run downloads what it needs into .venv.
setlocal
set "HERE=%~dp0"
set "VENV=%HERE%.venv"
fc /b "%HERE%requirements.txt" "%VENV%\installed.txt" >nul 2>&1 && goto run

echo Setting up MoviMax. This happens once and takes a minute or two...
set "PYTHON=py -3"
py -3 --version >nul 2>&1 || set "PYTHON=python"
%PYTHON% -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 || goto nopython
%PYTHON% -m venv "%VENV%" || goto failed
"%VENV%\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r "%HERE%requirements.txt" || goto failed
copy /y "%HERE%requirements.txt" "%VENV%\installed.txt" >nul

:run
if "%~1"=="--version" (
    "%VENV%\Scripts\python.exe" "%HERE%video_editor.py" --version
    exit /b
)
start "" "%VENV%\Scripts\pythonw.exe" "%HERE%video_editor.py" %*
exit /b

:nopython
echo MoviMax needs Python 3.10 or newer: https://www.python.org/downloads/
pause
exit /b 1

:failed
echo.
echo Setup didn't finish. Check your internet connection and try again.
pause
exit /b 1
