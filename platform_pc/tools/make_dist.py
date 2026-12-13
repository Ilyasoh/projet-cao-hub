"""Construit le pack portable ProjetCAO (zip sans installateur, sans UAC).

La base livree est seedee : catalogue des 141 repos uniquement, sans projets,
documents ni historique de lancements personnels.

Usage :
  py tools/make_dist.py                 (reutilise platform_pc/dist/ProjetCAO)
  py tools/make_dist.py --build         (reconstruit l'exe PyInstaller d'abord)
"""
import argparse
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent  # platform_pc/
ROOT = BASE.parent
BUILD_NAME = "ProjetCAO"

USER_TABLES = (
    "can_signals", "can_messages", "simulation_jobs", "requirements",
    "ai_proposals", "audit_log", "assembly_items", "assemblies",
    "bom_items", "revisions", "documents", "parts", "projects",
    "launch_jobs", "macro_runs", "change_requests",
)

DEMARRER_BAT = r"""@echo off
REM Demarre le hub Projet CAO et ouvre le navigateur (aucun droit admin)
setlocal
cd /d "%~dp0"
if not exist "ProjetCAO.exe" (
  echo ProjetCAO.exe introuvable. Dezippez tout le dossier avant de lancer.
  pause
  exit /b 1
)
start "Projet CAO" /min "ProjetCAO.exe"
powershell -NoProfile -ExecutionPolicy Bypass -Command "for($i=0; $i -lt 40; $i++){ try { $c = New-Object Net.Sockets.TcpClient('127.0.0.1', 8765); $c.Close(); exit 0 } catch { Start-Sleep -Milliseconds 500 } }; exit 1"
if errorlevel 1 (
  echo Le hub n'a pas repondu sur le port 8765. Voir logs\server.log.
  pause
  exit /b 1
)
start "" http://127.0.0.1:8765
"""

AUTO_BAT = r"""@echo off
REM Demarrage automatique a l'ouverture de session (sans UAC)
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws=New-Object -ComObject WScript.Shell; $l=$ws.CreateShortcut($env:APPDATA+'\Microsoft\Windows\Start Menu\Programs\Startup\ProjetCAO.lnk'); $l.TargetPath='%~dp0ProjetCAO.exe'; $l.WorkingDirectory='%~dp0'; $l.WindowStyle=7; $l.Save(); Start-Process -WindowStyle Minimized -FilePath '%~dp0ProjetCAO.exe' -WorkingDirectory '%~dp0'"
echo Raccourci de session cree : %APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\ProjetCAO.lnk
pause
"""

README_TXT = """PROJET CAO - HUB PORTABLE (Windows)
===================================

1. DEMARRER
   Double-clic sur Demarrer.bat
   Le navigateur s'ouvre sur http://127.0.0.1:8765

   Si Windows affiche "Windows a protege votre PC" :
   Informations complementaires > Executer quand meme
   (l'executable n'est pas signe, il est sain)

2. DEMARRAGE AUTOMATIQUE (optionnel)
   Double-clic sur Installer_Demarrage.bat
   Le hub redemarre a chaque ouverture de session.

3. CE QUE FAIT LE HUB
   - 141 depots CAO/ingenierie, 102 lancables en 1 clic
   - 39 refuses avec une fiche honnete (raison + condition)
   - Installation sans droits administrateur

4. INTERNET ET DISQUE
   - Internet requis : les lancements clonent les depots GitHub
     dans storage\\hub\\ (peut atteindre plusieurs Go)
   - Les outils hote (FreeCAD, AutoCAD, SolidWorks, Node.js...)
     restent a installer sur chaque PC : le hub les detecte
     et le signale

5. ARRET / DESINSTALLATION
   Fermer la fenetre "Projet CAO" (barre des taches)
   Desinstallation : supprimer ce dossier
   (si demarrage auto : supprimer ProjetCAO.lnk dans
    %APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Startup)

6. DONNEES
   master.db = catalogue seul, sans donnees personnelles.
   Vos projets CAO vont dans storage\\projects\\<id>\\.

7. DEPANNAGE
   Logs : logs\\server.log
   Port deja utilise : fermer l'autre instance ou definir
   PROJET_CAO_PORT avant de lancer ProjetCAO.exe.
"""


def make_seed_db(src, dst):
    """Copie la base source en ne gardant que le catalogue (repos, categories)."""
    src, dst = Path(src), Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    src_con = sqlite3.connect(src)
    dst_con = sqlite3.connect(dst)
    try:
        src_con.backup(dst_con)
        existing = {
            r[0] for r in dst_con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table in USER_TABLES:
            if table in existing:
                dst_con.execute(f"DELETE FROM {table}")
        dst_con.commit()
        dst_con.execute("VACUUM")
    finally:
        dst_con.close()
        src_con.close()
    return dst


def write_launchers(app_dir):
    for name, content in (
        ("Demarrer.bat", DEMARRER_BAT),
        ("Installer_Demarrage.bat", AUTO_BAT),
        ("README.txt", README_TXT),
    ):
        (app_dir / name).write_text(content, encoding="utf-8", newline="\r\n")


def make_zip(app_dir, zip_path):
    app_dir, zip_path = Path(app_dir), Path(zip_path)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in sorted(app_dir.rglob("*")):
            if path.is_file():
                z.write(path, path.relative_to(app_dir.parent))
    return zip_path


def assemble_portable(exe_dir, out_dir, db_src, hub_dir=None, zip_path=None):
    exe_dir, out_dir = Path(exe_dir), Path(out_dir)
    exe = exe_dir / f"{BUILD_NAME}.exe"
    if not exe.exists():
        raise FileNotFoundError(f"Executable absent: {exe}")
    app_dir = out_dir / BUILD_NAME
    if app_dir.exists():
        shutil.rmtree(app_dir)
    shutil.copytree(exe_dir, app_dir)
    if hub_dir and Path(hub_dir).exists():
        shutil.copytree(hub_dir, app_dir / "hub", dirs_exist_ok=True)
    make_seed_db(db_src, app_dir / "master.db")
    write_launchers(app_dir)
    if zip_path:
        make_zip(app_dir, zip_path)
    return app_dir


def build_exe():
    venv_python = BASE / ".venv-win" / "Scripts" / "python.exe"
    if not venv_python.exists():
        raise SystemExit("Venv absent : platform_pc/.venv-win (voir tools/build_exe.bat)")
    cmd = [
        str(venv_python), "-m", "PyInstaller", "--onedir", "--noconfirm",
        "--name", BUILD_NAME,
        "--add-data", "static;static",
        "--add-data", "tools;tools",
        "--add-data", "macros;macros",
        "--collect-submodules", "uvicorn",
        "--hidden-import", "multipart",
        "--collect-submodules", "httpx",
        "--collect-submodules", "httpcore",
        "app.py",
    ]
    subprocess.run(cmd, cwd=str(BASE), check=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Pack portable ProjetCAO (zip sans admin)")
    parser.add_argument("--build", action="store_true", help="reconstruire l'exe avant l'assemblage")
    parser.add_argument("--exe-dir", default=str(BASE / "dist" / BUILD_NAME))
    parser.add_argument("--db", default=str(ROOT / "master.db"))
    parser.add_argument("--hub", default=str(BASE / "hub"))
    parser.add_argument("--out", default=str(BASE / "dist" / "portable"))
    parser.add_argument("--zip", default=str(BASE / "dist" / "ProjetCAO_portable.zip"))
    args = parser.parse_args(argv)
    if args.build:
        build_exe()
    app_dir = assemble_portable(args.exe_dir, args.out, args.db, args.hub, args.zip)
    print(f"Dossier : {app_dir}")
    print(f"ZIP     : {args.zip}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
