@echo off
REM Projet CAO - Plateforme PC type CATIA - demarrage local Windows
cd /d %~dp0
echo Installation des dependances (si besoin)...
python -m pip install -r requirements.txt
echo Demarrage du serveur local sur http://127.0.0.1:8765
start "" http://127.0.0.1:8765
python -m uvicorn app:app --host 127.0.0.1 --port 8765
pause
