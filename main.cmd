@echo off
setlocal DisableDelayedExpansion
set "NoDefaultCurrentDirectoryInExePath=1"
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=0"
set "BOOT=%~dp0scripts\bootstrap.py"
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "CHECK=import sys; sys.exit(not (sys.version_info[:2] in [(3,11),(3,12)] and sys.maxsize.bit_length()==63))"
set "TRIED_WINGET="
set "FLAGS="

if /i "%~1"=="repair" goto system
set "PY=%VENV_PY%"
if not exist "%PY%" goto system
"%PY%" -I -c "%CHECK%" >nul 2>&1
if not errorlevel 1 goto run

:system
for %%P in (py.exe) do set "PY=%%~$PATH:P"
if not defined PY goto direct
set "FLAGS=-3.12"
"%PY%" %FLAGS% -I -c "%CHECK%" >nul 2>&1
if not errorlevel 1 goto run
set "FLAGS=-3.11"
"%PY%" %FLAGS% -I -c "%CHECK%" >nul 2>&1
if not errorlevel 1 goto run

:direct
set "FLAGS="
for %%P in (python.exe) do set "PY=%%~$PATH:P"
if not defined PY goto known
if /i "%PY%"=="%VENV_PY%" goto known
if /i "%PY%"=="%LOCALAPPDATA%\Microsoft\WindowsApps\python.exe" goto known
"%PY%" -I -c "%CHECK%" >nul 2>&1
if not errorlevel 1 goto run

:known
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" goto older
"%PY%" -I -c "%CHECK%" >nul 2>&1
if not errorlevel 1 goto run
:older
set "PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not exist "%PY%" goto missing
"%PY%" -I -c "%CHECK%" >nul 2>&1
if not errorlevel 1 goto run

:missing
if defined TRIED_WINGET goto error
if /i "%~1"=="install" goto install
if /i "%~1"=="repair" goto install
if not "%~1"=="" goto error
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "exit [int]([Console]::IsInputRedirected -or [Console]::IsOutputRedirected)"
if errorlevel 1 goto error
"%SystemRoot%\System32\choice.exe" /c SN /m "Falta Python. Instalar Python 3.12 con winget?"
if errorlevel 3 goto error
if errorlevel 2 exit /b 0
if not errorlevel 1 exit /b 130

:install
set "TRIED_WINGET=1"
for %%P in (winget.exe) do set "WINGET=%%~$PATH:P"
if not defined WINGET set "WINGET=%LOCALAPPDATA%\Microsoft\WindowsApps\winget.exe"
if not exist "%WINGET%" goto error
"%WINGET%" install --exact --id Python.Python.3.12 --source winget --scope user --silent --disable-interactivity --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto error
goto system

:error
echo Falta Python 3.11 o 3.12 de 64 bits. Instala Python desde https://www.python.org/downloads/windows/ y reabre la terminal. 1>&2
echo Vuelve a ejecutar main.cmd install. 1>&2
exit /b 1

:run
"%PY%" %FLAGS% -I -X utf8 "%BOOT%" %*
exit /b %ERRORLEVEL%
