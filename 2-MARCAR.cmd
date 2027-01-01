@echo off
cd /d C:\ChezzDetector\programa
C:\ChezzDetector\venv\Scripts\python -m chezz_detector marcar
echo.
echo Ahora se reinicia el detector para usar las marcas nuevas.
pause
powershell -NoProfile -Command "Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File \"%~dp0instalar.ps1\" -SoloReiniciar'"
