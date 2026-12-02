@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo APL Production: установка (один раз)...
where python >nul 2>nul || (echo Python не найден. Установите Python 3.11+ с отметкой "Add python.exe to PATH". & pause & exit /b 1)
if not exist .venv python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (echo Ошибка установки библиотек. & pause & exit /b 1)
echo.
echo Готово. Запуск - ЗАПУСТИТЬ.bat, адрес http://127.0.0.1:5000
pause
