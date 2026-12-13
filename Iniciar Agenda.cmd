@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" abrir_agenda.py
) else (
    python abrir_agenda.py
)
if errorlevel 1 (
    echo.
    echo Revisa el mensaje anterior para volver a iniciar Agenda con IA.
    pause
)
