@echo off
rem Double-click this file to install Nova. It asks Windows for permission once (the "admin" question),
rem because making the sign-in tasks needs it. Nothing else here needs it.
rem When Windows asks for another account's password, that account runs the elevated part. So the installer first
rem notes who is signed in (name and SID) and hands both to the elevated part, which makes the sign-in tasks, the
rem shortcuts and the saved keys for that person (Install-Suite.ps1 -Elevate, then -AsUser / -AsSid).
rem A double-click (no arguments) opens the Nova window instead, with no console: it asks Windows for permission
rem itself, once, only for the step that needs it. Any argument (-Update, -Select ...) keeps the console installer.
setlocal
set "HERE=%~dp0"
if not exist "%HERE%Install-Suite.ps1" (
    echo The Nova files are not all here. If you opened this from inside the zip, first right-click the zip,
    echo choose Extract All, then double-click Install-Nova.cmd in the extracted SuitePack\suite folder.
    echo.
    pause
    exit /b 1
)
set "BLOCKED="
if "%~1"=="" (
    rem First a look, in this window, that Windows lets the installer run at all: the next line is hidden, so a refusal
    rem ^(a rule of a work or school PC, an antivirus that took a file^) would show nothing.
    echo Opening Nova...
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%HERE%Install-Suite.ps1" -Probe || set "BLOCKED=1"
    if defined BLOCKED (
        echo.
        echo Nova could not start on this PC. The lines above say why.
        echo If they speak of scripts, signing or a policy: this is a rule of the PC. Ask the person who looks after it.
        echo If a file is missing: look in your antivirus history, allow Nova, then extract the whole zip again.
        echo.
        pause
        exit /b 1
    )
    start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%HERE%Install-Suite.ps1" -Window
    exit /b 0
)
fltmc >nul 2>&1
if errorlevel 1 (
    echo Nova needs your permission so its apps can start when you sign in. Windows will ask once.
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%HERE%Install-Suite.ps1" -Elevate %*
    echo.
    pause
    exit /b
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%HERE%Install-Suite.ps1" %*
echo.
pause
