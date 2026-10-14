@echo off
REM Windows: double-click to connect this notebook to AP Checker
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (py -3 poc_agent.py) else (python poc_agent.py)
pause
