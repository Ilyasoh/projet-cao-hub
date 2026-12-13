@echo off
REM Build de l'executable Windows (one-dir) depuis platform_pc.
cd /d "%~dp0.."
REM Requiert le venv propre .venv-win (voir tools/build_exe.bat : creation si absent)
if not exist .venv-win\Scripts\python.exe (
  python -m venv .venv-win
  .venv-win\Scripts\pip.exe install fastapi uvicorn python-multipart reportlab pyinstaller
)
.venv-win\Scripts\python -m PyInstaller --onedir --noconfirm --name ProjetCAO --add-data "static;static" --add-data "tools;tools" --add-data "macros;macros" --collect-submodules uvicorn --hidden-import multipart app.py
if %ERRORLEVEL% EQU 0 (
  echo BUILD_OK
) else (
  echo BUILD_ECHEC code %ERRORLEVEL%
)
