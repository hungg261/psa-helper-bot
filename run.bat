@echo off
cd /d "%~dp0"

:restart
echo [%date% %time%] Updating bot files...
git pull
if errorlevel 1 (
	echo git pull failed. Retrying in 30 seconds...
	timeout /t 30 /nobreak >nul
	goto restart
)

echo [%date% %time%] Starting bot...
python -u src/main.py
set "exit_code=%errorlevel%"

if "%exit_code%"=="0" (
	echo Bot shut down intentionally. Exiting supervisor.
	exit /b 0
) else (
	echo Bot exited with code %exit_code%. Restarting in 10 seconds...
	timeout /t 10 /nobreak >nul
)
goto restart