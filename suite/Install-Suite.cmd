@echo off
rem Double-click this file to install the Suite. It asks Windows for permission once (the "admin" question),
rem because making the sign-in tasks needs it. Nothing else here needs it.
rem When Windows asks for another account's password, that account runs the elevated part. So the installer first
rem notes who is signed in (name and SID) and hands both to the elevated part, which makes the sign-in tasks, the
rem shortcuts and the saved keys for that person (Install-Suite.ps1 -Elevate, then -AsUser / -AsSid).
setlocal
set "HERE=%~dp0"
if not exist "%HERE%Install-Suite.ps1" (
    echo The Suite files are not all here. If you opened this from inside the zip, first right-click the zip,
    echo choose Extract All, then double-click Install-Suite.cmd in the extracted SuitePack\suite folder.
    echo.
    pause
    exit /b 1
)
fltmc >nul 2>&1
if errorlevel 1 (
    echo The Suite installer needs your permission to make its sign-in tasks. Windows will ask once.
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%HERE%Install-Suite.ps1" -Elevate %*
    echo.
    pause
    exit /b
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%HERE%Install-Suite.ps1" %*
echo.
pause
