@echo off
rem Old name, kept for one release so old instructions still work. The installer is now Install-Nova.cmd.
call "%~dp0Install-Nova.cmd" %*
exit /b %errorlevel%
