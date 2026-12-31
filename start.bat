@echo off
cd /d "%~dp0"
if exist .venv\installed.txt goto run
echo First run: installing required packages. This takes a few minutes.
if not exist .venv\Scripts\python.exe py -3 -m venv .venv
if not exist .venv\Scripts\python.exe goto nopython
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
echo ok> .venv\installed.txt
:run
start "" .venv\Scripts\pythonw.exe -m esp32_manager
exit /b 0
:nopython
echo Python 3.10 or later is required: https://www.python.org/downloads/
pause
exit /b 1
:failed
echo Installation failed. Check the network connection and run this file again.
pause
exit /b 1
