@echo off
rem A TRIAL of the Suite: safe on a PC that already runs Jarvis, Second Brain or the agents on their own.
rem It never asks for administrator rights, never asks for keys, uses no PIN, downloads no models, makes switched-off
rem sign-in tasks named "Suite Trial - ..." in its own folder (SuiteTrial), and starts or stops nothing.
rem It can only run a trial: the switches below are fixed, and the installer refuses -Update together with -Trial.
rem Run it from a normal (not elevated) command prompt, for example:
rem     Install-Suite-Trial.cmd -Select jarvis,second-brain -Target D:\Apps\SuiteTrial
rem "python -m suite remove" in the trial folder takes away everything it made.
setlocal
set "HERE=%~dp0"
if not exist "%HERE%Install-Suite.ps1" (
    echo The Suite files are not all here. Extract the zip first, then run this from the extracted suite folder.
    pause
    exit /b 1
)
fltmc >nul 2>&1
if not errorlevel 1 (
    echo This window is elevated ^(Run as administrator^). A trial runs only from a normal window, so nothing was done.
    pause
    exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%HERE%Install-Suite.ps1" -Trial -NoKeys -SkipSetup %*
echo.
pause
