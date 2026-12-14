@echo off
rem Old name, kept for one release so old instructions still work. The trial installer is now Install-Nova-Trial.cmd.
call "%~dp0Install-Nova-Trial.cmd" %*
exit /b %errorlevel%
