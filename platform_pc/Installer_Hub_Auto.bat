@echo off
REM Hub Projet CAO : raccourci de demarrage automatique (session, sans UAC)
REM Relancable sans risque : recree le raccourci et demarre le watchdog.
setlocal
set "HERE=%~dp0"
set "PYW=C:\Windows\pyw.exe"
for /f "delims=" %%i in ('where pyw 2^>nul') do set "PYW=%%i"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws=New-Object -ComObject WScript.Shell; $l=$ws.CreateShortcut($env:APPDATA+'\Microsoft\Windows\Start Menu\Programs\Startup\ProjetCAO_Hub.lnk'); $l.TargetPath='%PYW%'; $l.Arguments='%HERE%hub_service.py'; $l.WorkingDirectory='%HERE%'; $l.WindowStyle=7; $l.Save(); Start-Process -WindowStyle Hidden -FilePath '%PYW%' -ArgumentList '%HERE%hub_service.py'"
echo Raccourci cree : Demarrage\ProjetCAO_Hub.lnk
echo Watchdog demarre : hub_service.py (log : logs\hub_service.log)
echo Hub : http://127.0.0.1:8765
pause
