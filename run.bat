@echo off
rem LivePhoto Studio launcher (ASCII-only batch; Chinese UI/output is handled by launcher.py)
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"

py -3.12 -c "import sys" >nul 2>nul
if not errorlevel 1 goto use_py312
py -3 -c "import sys" >nul 2>nul
if not errorlevel 1 goto use_py3
python -c "import sys" >nul 2>nul
if not errorlevel 1 goto use_python
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" goto use_local
if exist "C:\Users\zhang\AppData\Local\Programs\Python\Python312\python.exe" goto use_user

echo [ERROR] Python 3 was not found.
echo Please install Python 3.12 (check "Add python.exe to PATH") and run run.bat again.
pause
exit /b 1

:use_py312
py -3.12 "%~dp0launcher.py" %*
goto finished

:use_py3
py -3 "%~dp0launcher.py" %*
goto finished

:use_python
python "%~dp0launcher.py" %*
goto finished

:use_local
"%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%~dp0launcher.py" %*
goto finished

:use_user
"C:\Users\zhang\AppData\Local\Programs\Python\Python312\python.exe" "%~dp0launcher.py" %*
goto finished

:finished
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" pause
exit /b %EXIT_CODE%
