@echo off
REM Build de l'installateur per-user (sans UAC) depuis le pack portable.
REM Prerequis : py tools\make_dist.py --build  (pack dans dist\portable\ProjetCAO)
setlocal
set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=C:\Program Files\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
  echo Inno Setup 6 introuvable.
  echo Installer une fois : https://jrsoftware.org/isdl.php  ^(droits admin requis^)
  echo Puis relancer ce script.
  pause
  exit /b 1
)
if not exist "%~dp0..\dist\portable\ProjetCAO\ProjetCAO.exe" (
  echo Pack portable absent : lancer d'abord  py tools\make_dist.py --build
  pause
  exit /b 1
)
"%ISCC%" "%~dp0ProjetCAO.iss"
if %ERRORLEVEL% EQU 0 (
  echo BUILD_OK  dist\ProjetCAO_Setup.exe
) else (
  echo BUILD_ECHEC code %ERRORLEVEL%
)
pause
