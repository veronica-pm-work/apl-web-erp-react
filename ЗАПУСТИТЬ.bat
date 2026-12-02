@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv\Scripts\flask.exe (echo Сначала запустите УСТАНОВИТЬ.bat & pause & exit /b 1)
echo APL Production: http://127.0.0.1:5000  (остановить - закрыть окно или Ctrl+C)
start "" http://127.0.0.1:5000
.venv\Scripts\flask.exe --app wsgi run --host 127.0.0.1 --port 5000
pause
