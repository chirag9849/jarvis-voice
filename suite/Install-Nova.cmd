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
if "%~1"=="" (
    start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%HERE%Install-Suite.ps1" -Window
    exit /b 0
)
fltmc >nul 2>&1
if errorlevel 1 (
    echo The Nova installer needs your permission to make its sign-in tasks. Windows will ask once.
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%HERE%Install-Suite.ps1" -Elevate %*
    echo.
    pause
    exit /b
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%HERE%Install-Suite.ps1" %*
echo.
pause
