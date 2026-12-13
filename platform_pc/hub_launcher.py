"""Lancement 1-clic des repos du catalogue (v1 : OpenSCAD + modeles).

GUI : installation via Pinokio/pterm (repli winget), lancement natif.
Donnees : clone git leger puis ouverture du .scad dans OpenSCAD.
"""
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import webbrowser
import zipfile
from datetime import datetime, timezone
from pathlib import Path

def _app_base():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE = _app_base()
HUB_DIR = BASE / "hub"
PTERM = HUB_DIR / "node_modules" / ".bin" / "pterm.cmd"
PINOKIO_HOME = Path(os.environ.get("PINOKIO_HOME", r"C:\pinokio"))
PINOKIO_EXE_CANDIDATES = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Pinokio" / "Pinokio.exe",
    Path(r"C:\Program Files\Pinokio\Pinokio.exe"),
]
CONTROL_URL = "http://127.0.0.1:42000/"
OPENS_CAD_SNAPSHOT = "https://files.openscad.org/snapshots/OpenSCAD-2025.11.30-x86-64.zip"
OPENS_CAD_SNAPSHOT_DIR = "OpenSCAD-2025.11.30-x86-64"
FREE_CAD_URL = "https://github.com/FreeCAD/FreeCAD/releases/download/26.3/FreeCAD_26.3-Windows-x86_64.7z"
FREE_CAD_ARCHIVE_DIR = "FreeCAD_26.3-Windows-x86_64"
LIBRECAD_URL = (
    "https://github.com/LibreCAD/LibreCAD/releases/download/v2.2.1.6/"
    "LibreCAD-v2.2.1.6-win64-msvc.exe"
)
SOLVESPACE_URL = (
    "https://github.com/solvespace/solvespace/releases/download/v3.3/solvespace_x64.exe"
)
MAYO_URL = (
    "https://github.com/fougue/mayo/releases/download/v0.10.0/"
    "Mayo-0.10.0-win64-binaries.zip"
)
MAYO_ARCHIVE_DIR = "Mayo-0.10.0-win64-binaries"
DUNE3D_MSI_URL = "https://github.com/dune3d/dune3d/releases/download/v1.4.0/dune3d-1.4.0-x64.msi"
OBDIUM_MSI_URL = (
    "https://github.com/provrb/obdium/releases/download/v1.6.0/obdium_1.6.0_x64_en-US.msi"
)
FORGENT3D_SETUP_URL = (
    "https://github.com/forgent3d/forgent3d-desktop/releases/download/v0.8.0/"
    "Forgent3D.Setup.0.8.0.exe"
)
OPENCADSTUDIO_MSI_URL = (
    "https://github.com/HakanSeven12/OpenCADStudio/releases/download/v2026.49/"
    "OpenCADStudio-v2026.49-windows-x86_64-installer.msi"
)
CANDEV_7Z_URL = (
    "https://github.com/GENIVI/CANdevStudio/releases/download/v1.2.2/"
    "CANdevStudio-1.2.2-Windows-standalone.7z"
)
LIBREPCB_ZIP_URL = (
    "https://download.librepcb.org/releases/2.1.1/librepcb-2.1.1-windows-x86_64.zip"
)
LEOCAD_SETUP_URL = (
    "https://github.com/leozide/leocad/releases/download/v26.09/LeoCAD-Windows-26.09.exe"
)
QCAD_ZIP_URL = (
    "https://www.qcad.org/archives/qcad/qcad-27.1.0-trial-win64-qt6.zip"
)
SEVEN_ZR_URL = "https://www.7-zip.org/a/7zr.exe"
BLENDER_ZIP_URL = (
    "https://download.blender.org/release/Blender4.5/blender-4.5.9-windows-x64.zip"
)

MODEL_ROUTES = [
    ("openscad", {".scad"}),
    ("freecad", {".fcstd"}),
    ("librecad", {".dxf"}),
    ("mayo", {".step", ".stp", ".iges", ".igs", ".brep", ".stl", ".obj", ".glb", ".gltf", ".3mf"}),
]

RECIPES = {
    "openscad/openscad": {"kind": "gui", "app": "openscad"},
    "FreeCAD/FreeCAD": {"kind": "gui", "app": "freecad"},
    "LibreCAD/LibreCAD": {"kind": "gui", "app": "librecad"},
    "solvespace/solvespace": {"kind": "gui", "app": "solvespace"},
    "fougue/mayo": {"kind": "gui", "app": "mayo"},
    "dune3d/dune3d": {"kind": "gui", "app": "dune3d"},
    "provrb/obdium": {"kind": "gui", "app": "obdium"},
    "storytold/cadcraft": {"kind": "gui", "app": "cadcraft"},
    "tangency-labs/solidcraft": {"kind": "gui", "app": "solidcraft"},
    "CadQuery/CQ-editor": {"kind": "gui", "app": "cqeditor"},
    "forgent3d/forgent3d-desktop": {"kind": "gui", "app": "forgent3d"},
    "mitcad/Mitcad": {"kind": "gui", "app": "mitcad"},
    "HakanSeven12/OpenCADStudio": {"kind": "gui", "app": "opencadstudio"},
    "Kai-Jungsthoefel/SOMA": {"kind": "gui", "app": "soma"},
    "GENIVI/CANdevStudio": {"kind": "gui", "app": "candevstudio"},
    "LibrePCB/LibrePCB": {"kind": "gui", "app": "librepcb"},
    "leozide/leocad": {"kind": "gui", "app": "leocad"},
    "openscad/openscad-playground": {"kind": "web", "app": "openscad-playground"},
    "xiangechen/chili3d": {"kind": "web", "app": "chili3d"},
    "mlt131220/Astral3D": {"kind": "web", "app": "Astral3D"},
    "CADmium-Co/CADmium": {"kind": "web", "app": "CADmium"},
    "AFangTeam/PrintLab": {"kind": "web", "app": "PrintLab"},
    "pascalorg/editor": {"kind": "web", "app": "PascalEditor"},
    "qcad/qcad": {"kind": "gui", "app": "qcad"},
    "hannobraun/fornjot": {"kind": "gui", "app": "fornjot"},
    "partcad/partcad": {"kind": "cli", "app": "partcad"},
    "hildogjr/KiCost": {"kind": "cli", "app": "kicost"},
    "Ircama/ELM327-emulator": {"kind": "cli", "app": "elm327"},
    "Rhoban/onshape-to-robot": {"kind": "cli", "app": "onshape-to-robot"},
    "atopile/atopile": {"kind": "cli", "app": "atopile"},
    "kennetek/gridfinity-rebuilt-openscad": {"kind": "data", "app": "openscad", "entry": None},
    "ostat/gridfinity_extended_openscad": {
        "kind": "data", "app": "openscad", "entry": "gridfinity_baseplate.scad"
    },
    "revarbat/snappy-reprap": {"kind": "data", "app": "openscad", "entry": "full_assembly.scad"},
    "riskable/keycap_playground": {
        "kind": "data", "app": "openscad", "entry": "keycap_playground.scad"
    },
}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dry_run():
    return os.environ.get("PROJET_CAO_LAUNCH_DRY_RUN") == "1"


def get_job(db_path, job_id):
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        row = con.execute("SELECT * FROM launch_jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def tail_log(log_path, lines=200):
    if not log_path:
        return ""
    path = Path(log_path)
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace")
    return "\n".join(text.splitlines()[-lines:])


def _set_status(db_path, job_id, status, message=None, pid=None):
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "UPDATE launch_jobs SET status=?, message=COALESCE(?,message), "
            "pid=COALESCE(?,pid), updated_at=? WHERE id=?",
            (status, message, pid, _now(), job_id),
        )
        con.commit()
    finally:
        con.close()


def _log(log_path, message):
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as f:
        f.write(f"[{datetime.now().strftime('%H:%M:%S')}] {message}\n")


def start_job(db_path, repo, storage):
    now = _now()
    con = sqlite3.connect(db_path)
    try:
        cur = con.execute(
            "INSERT INTO launch_jobs(repo_id, action, status, created_at, updated_at) "
            "VALUES(?,?,?,?,?)",
            (repo["id"], "launch", "queued", now, now),
        )
        job_id = cur.lastrowid
        log_path = Path(storage) / "launches" / f"job_{job_id}.log"
        con.execute("UPDATE launch_jobs SET log_path=? WHERE id=?", (str(log_path), job_id))
        con.commit()
    finally:
        con.close()
    threading.Thread(
        target=run_job,
        args=(job_id, db_path, dict(repo), Path(storage), log_path),
        daemon=True,
    ).start()
    return job_id


def run_job(job_id, db_path, repo, storage, log_path):
    try:
        recipe = RECIPES.get(repo["full_name"])
        auto = recipe is None
        kind = repo.get("runnable_kind")
        if auto and kind not in ("data", "resource", "mcp", "plugin", "lib"):
            raise RuntimeError("Aucune recette")
        if _dry_run():
            _set_status(db_path, job_id, "installing")
            _log(log_path, "DRY RUN: verification disque OK")
            _set_status(db_path, job_id, "starting")
            _log(log_path, "DRY RUN: installation simulee")
            _log(log_path, "DRY RUN: lancement simule")
            _set_status(db_path, job_id, "succeeded", message="dry-run")
            return
        _check_disk(storage)
        if auto and kind == "resource":
            _set_status(db_path, job_id, "starting")
            url = repo.get("homepage") or repo.get("html_url")
            if not url:
                raise RuntimeError("URL absente")
            _log(log_path, f"Ouverture du lien: {url}")
            webbrowser.open(url)
            _set_status(db_path, job_id, "succeeded", message=f"Page ouverte: {url}")
        elif recipe and recipe["kind"] == "web":
            _set_status(db_path, job_id, "installing")
            if recipe["app"] in SERVER_APPS:
                _ensure_server(recipe["app"], storage, log_path)
                _set_status(db_path, job_id, "starting")
                proc, url = _launch_server(recipe["app"], storage, log_path)
                _set_status(
                    db_path, job_id, "succeeded",
                    message=f"{recipe['app']}: {url}", pid=proc.pid,
                )
            else:
                _ensure_web(recipe["app"], storage, log_path)
                _set_status(db_path, job_id, "succeeded", message="Application web prete")
        elif recipe and recipe["kind"] == "gui":
            _set_status(db_path, job_id, "installing")
            exe = _ensure_app(recipe["app"], log_path, db_path, job_id, storage)
            _set_status(db_path, job_id, "starting")
            proc = subprocess.Popen(
                [str(exe)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            _set_status(
                db_path, job_id, "succeeded",
                message=f"{recipe['app']} lance", pid=proc.pid,
            )
        elif recipe and recipe["kind"] == "cli":
            _set_status(db_path, job_id, "installing")
            _ensure_cli(recipe["app"], storage, log_path)
            _set_status(db_path, job_id, "starting")
            proc = _launch_cli(recipe["app"], storage, log_path)
            _set_status(
                db_path, job_id, "succeeded",
                message=f"Terminal ouvert: {recipe['app']}", pid=proc.pid,
            )
        elif auto and kind == "mcp":
            if repo["full_name"] not in MCP_APPS:
                raise RuntimeError("Pas de config MCP pour ce repo")
            _set_status(db_path, job_id, "installing")
            _ensure_mcp(storage, log_path)
            _set_status(db_path, job_id, "starting")
            path = write_mcp_config(repo, storage)
            _log(log_path, f"Config MCP ecrite: {path}")
            _set_status(db_path, job_id, "succeeded", message=f"Config MCP: {path}")
        elif auto and kind == "plugin" and repo["full_name"] in FREECAD_ADDONS:
            _set_status(db_path, job_id, "installing")
            dest = install_freecad_addon(repo, log_path)
            _log(log_path, f"Addon present: {dest}")
            _set_status(
                db_path, job_id, "succeeded",
                message=f"Addon FreeCAD: {dest.name} (redemarrer FreeCAD)",
            )
        elif auto and kind == "plugin" and repo["full_name"] in JUPYTER_APPS:
            _set_status(db_path, job_id, "installing")
            _ensure_jupyter(repo["full_name"], storage, log_path)
            _set_status(db_path, job_id, "starting")
            proc, url = _launch_jupyter(repo["full_name"], storage, log_path)
            _set_status(
                db_path, job_id, "succeeded",
                message=f"JupyterLab: {url}", pid=proc.pid,
            )
        elif auto and kind == "plugin" and repo["full_name"] in BLENDER_ADDONS:
            _set_status(db_path, job_id, "installing")
            exe, addon_dir = install_blender_addon(repo, storage, log_path)
            _set_status(db_path, job_id, "starting")
            proc = subprocess.Popen(
                [str(exe)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            _set_status(
                db_path, job_id, "succeeded",
                message=f"Blender + addon {addon_dir.name} lance",
                pid=proc.pid,
            )
        elif auto and kind == "plugin":
            raise RuntimeError("Pas d hote compatible (SolidWorks/skill)")
        elif auto and kind == "lib" and repo["full_name"] in LIB_APPS:
            _set_status(db_path, job_id, "installing")
            _ensure_lib(repo["full_name"], storage, log_path)
            _set_status(db_path, job_id, "starting")
            proc = _launch_lib(repo["full_name"], storage, log_path)
            _set_status(
                db_path, job_id, "succeeded",
                message=f"Terminal Python: {repo['full_name']}", pid=proc.pid,
            )
        elif auto and kind == "lib" and repo["full_name"] in NPM_CLI_APPS:
            _set_status(db_path, job_id, "installing")
            _ensure_npm_cli(repo["full_name"], storage, log_path)
            _set_status(db_path, job_id, "starting")
            proc = _launch_npm_cli(repo["full_name"], storage, log_path)
            _set_status(
                db_path, job_id, "succeeded",
                message=f"Terminal CLI: {NPM_CLI_APPS[repo['full_name']]['cmd']} ({repo['full_name']})",
                pid=proc.pid,
            )
        elif auto and kind == "lib" and repo["full_name"] in NODE_LIBS:
            _set_status(db_path, job_id, "installing")
            _ensure_node_lib(repo["full_name"], storage, log_path)
            _set_status(db_path, job_id, "starting")
            proc = _launch_node_lib(repo["full_name"], storage, log_path)
            _set_status(
                db_path, job_id, "succeeded",
                message=f"Terminal Node: {repo['full_name']} (globalThis.cad)",
                pid=proc.pid,
            )
        elif auto and kind == "lib":
            raise RuntimeError("Bibliotheque sans paquet pip verifie (pas de REPL)")
        else:
            _set_status(db_path, job_id, "installing")
            dest = _clone_repo(repo, storage, log_path, db_path, job_id)
            if auto:
                app, entry = _find_model(dest)
                _log(log_path, f"Routage auto: {app} -> {entry.name}")
            else:
                app = recipe["app"]
                entry = _find_entry(dest, recipe.get("entry"))
                _log(log_path, f"Modele: {entry}")
            exe = _ensure_app(app, log_path, db_path, job_id, storage)
            _set_status(db_path, job_id, "starting")
            proc = subprocess.Popen([str(exe), str(entry)], cwd=str(dest))
            _set_status(
                db_path, job_id, "succeeded",
                message=f"Modele ouvert: {entry.name}", pid=proc.pid,
            )
    except Exception as exc:
        job = get_job(db_path, job_id)
        if job and job["status"] == "stopped":
            return
        _log(log_path, f"ERREUR: {exc}")
        _set_status(db_path, job_id, "failed", message=str(exc))


def stop_job(db_path, job_id):
    job = get_job(db_path, job_id)
    if not job:
        raise KeyError(job_id)
    if job["status"] in ("succeeded", "failed", "stopped"):
        raise ValueError("Job deja termine")
    if job.get("pid"):
        subprocess.run(
            ["taskkill", "/PID", str(job["pid"]), "/T", "/F"], capture_output=True
        )
    _set_status(db_path, job_id, "stopped", message="Arrete")


def is_launchable(repo):
    return (
        repo["full_name"] in RECIPES
        or repo.get("runnable_kind") in ("data", "resource")
        or (repo.get("runnable_kind") == "mcp" and repo["full_name"] in MCP_APPS)
        or (repo.get("runnable_kind") == "plugin" and repo["full_name"] in FREECAD_ADDONS)
        or (repo.get("runnable_kind") == "plugin" and repo["full_name"] in JUPYTER_APPS)
        or (repo.get("runnable_kind") == "plugin" and repo["full_name"] in BLENDER_ADDONS)
        or (repo.get("runnable_kind") == "lib" and repo["full_name"] in LIB_APPS)
        or (repo.get("runnable_kind") == "lib" and repo["full_name"] in NPM_CLI_APPS)
        or (repo.get("runnable_kind") == "lib" and repo["full_name"] in NODE_LIBS)
    )


_BLOCK_REASONS = {
    "web": "Application web (source Vite sans build): hebergement local non disponible",
    "cli": "Outil en ligne de commande: pas encore de recette terminal",
    "mcp": "Serveur MCP: hote requis absent (AutoCAD/SolidWorks/KiCad) ou source non installable",
    "lib": "Bibliotheque sans REPL: noyau C/C++/Rust a compiler ou paquet pip non verifie",
    "plugin": "Plugin installe dans un hote absent (Blender/SolidWorks) ou skill d agent: pas une app",
}

_BLOCKED_REPOS = {
    "eyfel/mcp-server-solidworks": (
        "Serveur MCP archive par son auteur (version commerciale fermee)"
    ),
    "daobataotie/CAD-MCP": (
        "Serveur MCP pilotant AutoCAD via COM uniquement (pywin32): pas de "
        "backend portable, aucun outil ne fonctionne sans AutoCAD/GstarCAD/ZWCAD"
    ),
    "mixelpixx/KiCAD-MCP-Server": (
        "Serveur MCP KiCad: exige KiCad (installateur admin, ecarte) + build npm"
    ),
    "wzyn20051216/solidworks-automation-skill": (
        "Serveur MCP SolidWorks: SolidWorks absent + script qui reecrit la config des clients IA"
    ),
    "earthtojake/text-to-cad": (
        "Build statique vert mais frontend inutilisable seul: appelle /api/v1/* "
        "(apps/api node + cle LLM), non servi par le hub"
    ),
    "Adam-CAD/CADAM": (
        "Build statique vert mais app SaaS: isSupabaseConfigMissing bloque sur "
        "Supabase (auth/DB) + cles LLM (OpenAI/Anthropic) + billing, non fournis"
    ),
}


def launch_blocked_reason(repo):
    if repo.get("full_name") in _BLOCKED_REPOS:
        return _BLOCKED_REPOS[repo["full_name"]]
    kind = repo.get("runnable_kind")
    return _BLOCK_REASONS.get(kind, "Pas encore de recette de lancement sans UAC pour ce repo")


# ------------------------------------------------------- integrations refusees
# Niveau 2 : skills agent et config MCP copiables. Niveau 4 : fiche documentaire
# (motif verifie + condition de deverrouillage), pour les 39 repos non lancables.
_INTEGRATIONS = {
    # Skill agent : clone + copie dans le dossier skills du client
    "Haruhi764/OmniCAD-Skill": (
        "skills", "Skill agent installe ; DWG/PDF natif exige AutoCAD"),
    "BaratiLab/mechanical-engineering-skills": (
        "skills", "Suite de skills agent installee ; certaines taches appellent des outils externes"),
    "flowful-ai/cad-skill": (
        "skills", "Skill agent CadQuery/STL installe ; cadquery s installe a la demande"),
    "jherrodthomas/automotive-skills-suite": (
        "skills", "Suite de skills agent installee ; pas une application"),
    "wzyn20051216/solidworks-automation-skill": (
        "skills", "Skill installe ; execution native exige SolidWorks (sinon OCCT)"),
    # Config MCP : clone + venv + requirements + config client
    "daobataotie/CAD-MCP": (
        "mcp", "Config MCP installee ; AutoCAD/GstarCAD/ZWCAD requis pour executer"),
    # Fiches documentaires
    "BOMWiki/partmode": (
        "doc", "SaaS : compte et cle du service (pas de build local)"),
    "Fluid-CAD/FluidCAD": (
        "doc", "Agent + serveur LLM : cles API OpenAI/Anthropic requises"),
    "Open-Cascade-SAS/OCCT": (
        "doc", "Noyau C++ : build CMake hors perimetre (sources consultables)"),
    "RareSense/Nova3D": (
        "doc", "App web : backend et compte du service requis"),
    "marialarsson/tsugite": (
        "doc", "GUI Python : pas de binaire Windows publie"),
    "mkeeter/antimony": (
        "doc", "GUI Qt ancienne : build source lourd non couvert"),
    "ricosjp/truck": (
        "doc", "Kernel Rust sans app : deja exploitable via CADmium"),
    "wrong-nebula/sculta": (
        "doc", "Frontend + backend : pas de release Windows"),
    "Haskell-Things/ImplicitCAD": (
        "doc", "Haskell (GHC/stack) non installe : build source"),
    "reclosedev/pyautocad": (
        "doc", "Bibliotheque COM : AutoCAD installe requis"),
    "tpaviot/pythonocc-core": (
        "doc", "Bindings conda d OCCT : distribution conda requise"),
    "luanshixia/AutoCADCodePack": (
        "doc", "Bibliotheque AutoCAD .NET : AutoCAD requis"),
    "Adam-CAD/CADAM": (
        "doc", "SaaS Supabase + cles LLM : compte et cles requis"),
    "KittyCAD/text-to-cad-ui": (
        "doc", "UI Zoo : cle API Zoo + backend du service"),
    "Pan-Chera/Multi-Agent-CAD": (
        "doc", "Pile LLM multi-agents : cles API requises"),
    "Shpigford/nurb": (
        "doc", "SaaS : compte et cle du service"),
    "amagine-ai/Amagine3D": (
        "doc", "SaaS : generation distante, compte requis"),
    "eyfel/mcp-server-solidworks": (
        "doc", "MCP archive par l auteur ; version commerciale fermee"),
    "earthtojake/text-to-cad": (
        "doc", "Frontend seul : backend node + cle LLM requis"),
    "mixelpixx/KiCAD-MCP-Server": (
        "doc", "MCP KiCad : KiCad (admin, ecarte) + build npm"),
    "neka-nat/cad3dify": (
        "doc", "VLM/LLM : modeles et cles API requis"),
    "KiCad/kicad-source-mirror": (
        "doc", "KiCad : installateur admin (ecarte par contrainte)"),
    "COVESA/vsomeip": (
        "doc", "Middleware C++ Linux/Boost : pas de binaire Windows"),
    "MatthewKuKanich/CAN_Commander": (
        "doc", "GUI Qt + interface CAN physique requise"),
    "autoas/as-deprecated": (
        "doc", "Bibliotheque AUTOSAR C++ : pas d application"),
    "f-io/LIVI": (
        "doc", "GUI LVGL Linux framebuffer : pas de binaire Windows"),
    "linux-can/can-utils": (
        "doc", "Outils SocketCAN : noyau Linux requis"),
    "ros/solidworks_urdf_exporter": (
        "doc", "Plugin SolidWorks : hote proprietaire requis"),
    "datadrivenconstruction/cad2data-Revit-IFC-DWG": (
        "doc", "Plugin Revit : hote Autodesk requis"),
    "donalffons/opencascade.js": (
        "doc", "Build WASM casse et derive OCCT non maintenu"),
    "flyfish-dev/file-viewer": (
        "doc", "Build WASM casse ; visionneuse deja fournie par CADmium"),
    "HeyPuter/everything": (
        "doc", "SaaS Puter : compte du service requis"),
    "OpenSparX/MasterAgent": (
        "doc", "Pile agents LLM : cles API et orchestration requises"),
}

_MODE_LABELS = {"skills": "SKILL", "mcp": "MCP", "doc": "FICHE"}
_SKILLS_TARGET_ENV = "PROJET_CAO_SKILLS_DIR"


def integration_info(repo):
    if is_launchable(repo):
        return None
    entry = _INTEGRATIONS.get(repo.get("full_name"))
    if entry:
        mode, unlock = entry
    else:
        mode, unlock = "doc", launch_blocked_reason(repo)
    return {"mode": mode, "label": _MODE_LABELS[mode], "unlock": unlock}


def _skills_target_dir():
    custom = os.environ.get(_SKILLS_TARGET_ENV)
    return Path(custom) if custom else Path.home() / ".qoder" / "skills"


def _integration_slug(full_name):
    return full_name.replace("/", "__")


def _skill_display_name(skill_md, fallback):
    text = skill_md.read_text(encoding="utf-8", errors="replace")[:2000]
    match = re.search(r"^name:\s*([A-Za-z0-9._-]+)\s*$", text, re.MULTILINE)
    return match.group(1) if match else fallback


def _find_skill_files(root):
    found = []
    for path in root.rglob("SKILL.md"):
        rel = path.relative_to(root)
        if len(rel.parts) > 4:
            continue
        if any(part in (".git", "node_modules", "_template") for part in rel.parts):
            continue
        found.append(path)
    return found


def _find_skill_archives(root):
    found = []
    for path in root.rglob("*.skill"):
        rel = path.relative_to(root)
        if len(rel.parts) > 4 or not path.is_file():
            continue
        if any(part in (".git", "node_modules") for part in rel.parts):
            continue
        found.append(path)
    return found


def _safe_extract_zip(archive, dest):
    dest = Path(dest)
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            name = Path(member.filename.replace("\\", "/"))
            if name.is_absolute() or ".." in name.parts:
                raise RuntimeError(f"Archive .skill refusee: {member.filename}")
            bundle.extract(member, dest)


def _copy_skills(src_root, target, slug, log_path):
    skill_files = _find_skill_files(src_root)
    archives = _find_skill_archives(src_root)
    if not skill_files and not archives:
        raise RuntimeError("Aucun skill (SKILL.md ou archive .skill) dans le depot")
    total = len(skill_files) + len(archives)
    target.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns(".git")
    root_skill = next((p for p in skill_files if p.parent == src_root), None)
    if root_skill is not None:
        dest = target / _skill_display_name(root_skill, slug)
        if dest.exists():
            _log(log_path, f"Skill deja installe: {dest}")
            return {"count": total, "paths": [str(dest)], "root": True}
        shutil.copytree(src_root, dest, ignore=ignore)
        return {"count": total, "paths": [str(dest)], "root": True}
    if total > 40:
        dest = Path(src_root) / "skills_extracted"
        dest.mkdir(parents=True, exist_ok=True)
        if not any(dest.iterdir()):
            for archive in archives:
                _safe_extract_zip(archive, dest)
        return {"count": total, "paths": [str(dest)], "deferred": True}
    if total > 8:
        dest = target / slug
        if dest.exists():
            _log(log_path, f"Suite deja presente: {dest}")
            return {"count": total, "paths": [str(dest)], "suite": True}
        shutil.copytree(src_root, dest, ignore=ignore)
        if archives:
            unpacked = dest / "skills_extracted"
            unpacked.mkdir(exist_ok=True)
            for archive in archives:
                _safe_extract_zip(archive, unpacked)
        return {"count": total, "paths": [str(dest)], "suite": True}
    installed = []
    for skill_md in skill_files:
        dest = target / _skill_display_name(skill_md, skill_md.parent.name)
        if dest.exists():
            _log(log_path, f"Skill deja installe: {dest}")
            continue
        shutil.copytree(skill_md.parent, dest, ignore=ignore)
        installed.append(str(dest))
        _log(log_path, f"Skill copie: {dest}")
    staging = Path(src_root) / "_skill_unpack"
    for archive in archives:
        if staging.exists():
            shutil.rmtree(staging)
        _safe_extract_zip(archive, staging)
        for entry in staging.iterdir():
            dest = target / entry.name
            if dest.exists():
                _log(log_path, f"Skill deja installe: {dest}")
                continue
            shutil.move(str(entry), str(dest))
            installed.append(str(dest))
            _log(log_path, f"Skill extrait: {dest}")
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    return {"count": len(installed), "paths": installed, "suite": False}


def install_skills(repo, storage, log_path):
    slug = _integration_slug(repo["full_name"])
    src = Path(storage) / "hub" / "skills" / slug
    if not (src / ".git").exists():
        url = (repo.get("html_url") or "").rstrip("/")
        if not url.startswith("https://github.com/"):
            raise RuntimeError("URL de clone non autorisee")
        src.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Clone du depot skills: {url}")
        env = dict(os.environ, GIT_LFS_SKIP_SMUDGE="1")
        _run_cmd(
            [shutil.which("git") or "git", "clone", "--depth", "1", url + ".git", str(src)],
            log_path, env=env,
        )
    return _copy_skills(src, _skills_target_dir(), slug, log_path)


def install_mcp_config(repo, storage, log_path):
    slug = _integration_slug(repo["full_name"])
    src = Path(storage) / "hub" / "mcp" / "src" / slug
    if not (src / ".git").exists():
        url = (repo.get("html_url") or "").rstrip("/")
        if not url.startswith("https://github.com/"):
            raise RuntimeError("URL de clone non autorisee")
        src.parent.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, GIT_LFS_SKIP_SMUDGE="1")
        _run_cmd(
            [shutil.which("git") or "git", "clone", "--depth", "1", url + ".git", str(src)],
            log_path, env=env,
        )
    venv = Path(storage) / "hub" / "mcp" / f"venv_{slug}"
    venv_py = venv / "Scripts" / "python.exe"
    if not venv_py.exists():
        _run_cmd([sys.executable, "-m", "venv", str(venv)], log_path)
    requirements = src / "requirements.txt"
    marker = venv / ".requirements.installed"
    if requirements.exists() and not marker.exists():
        _run_cmd([str(venv_py), "-m", "pip", "install", "-r", str(requirements)], log_path)
        marker.write_text("ok", encoding="utf-8")
    server = src / "src" / "server.py"
    if not server.exists():
        raise RuntimeError("src/server.py absent du depot")
    out_dir = Path(storage) / "hub" / "mcp"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{slug}.mcp.json"
    payload = {"mcpServers": {"CAD": {"command": str(venv_py), "args": [str(server)]}}}
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def start_integration_job(db_path, repo, storage):
    info = integration_info(repo)
    if not info or info["mode"] == "doc":
        raise ValueError("Pas d installation pour ce repo (fiche documentaire)")
    now = _now()
    con = sqlite3.connect(db_path)
    try:
        cur = con.execute(
            "INSERT INTO launch_jobs(repo_id, action, status, created_at, updated_at) "
            "VALUES(?,?,?,?,?)",
            (repo["id"], "integrate", "queued", now, now),
        )
        job_id = cur.lastrowid
        log_path = Path(storage) / "launches" / f"job_{job_id}.log"
        con.execute("UPDATE launch_jobs SET log_path=? WHERE id=?", (str(log_path), job_id))
        con.commit()
    finally:
        con.close()
    threading.Thread(
        target=run_integration_job,
        args=(job_id, db_path, dict(repo), Path(storage), log_path),
        daemon=True,
    ).start()
    return job_id


def run_integration_job(job_id, db_path, repo, storage, log_path):
    try:
        info = integration_info(repo)
        _set_status(db_path, job_id, "installing")
        if info["mode"] == "skills":
            result = install_skills(repo, storage, log_path)
            if result.get("deferred"):
                message = (
                    f"Suite de {result['count']} skills stockee (non activee): "
                    f"{result['paths'][0]}"
                )
            elif result.get("root"):
                message = f"Skill installe: {result['paths'][0]} ({result['count']} SKILL.md)"
            elif result["suite"]:
                message = f"Suite de {result['count']} skills: {result['paths'][0]}"
            elif result["count"]:
                message = f"{result['count']} skill(s) installes dans {_skills_target_dir()}"
            else:
                message = "Skills deja installes"
            _set_status(db_path, job_id, "succeeded", message=message)
        elif info["mode"] == "mcp":
            path = install_mcp_config(repo, storage, log_path)
            _set_status(
                db_path, job_id, "succeeded",
                message=f"Config MCP: {path} (AutoCAD requis pour executer)",
            )
        else:
            raise RuntimeError("Pas d installation pour ce repo (fiche documentaire)")
    except Exception as exc:
        job = get_job(db_path, job_id)
        if job and job["status"] == "stopped":
            return
        _log(log_path, f"ERREUR: {exc}")
        _set_status(db_path, job_id, "failed", message=str(exc))


def fail_stale_jobs(db_path):
    con = sqlite3.connect(db_path)
    try:
        cur = con.execute(
            "UPDATE launch_jobs SET status='failed',"
            " message='Serveur redemarre pendant l operation', updated_at=?"
            " WHERE status IN ('queued','installing','starting')",
            (_now(),),
        )
        con.commit()
        return cur.rowcount
    finally:
        con.close()


def cache_info(storage):
    hub = Path(storage) / "hub"
    dirs = [p for p in hub.iterdir() if p.is_dir()] if hub.exists() else []
    total = 0
    for d in dirs:
        for f in d.rglob("*"):
            try:
                if f.is_file():
                    total += f.stat().st_size
            except OSError:
                pass
    return {"count": len(dirs), "size_mb": round(total / 1_048_576)}


def clear_cache(storage, db_path):
    con = sqlite3.connect(db_path)
    try:
        active = con.execute(
            "SELECT COUNT(*) FROM launch_jobs"
            " WHERE status IN ('queued','installing','starting')"
        ).fetchone()[0]
    finally:
        con.close()
    if active:
        raise ValueError("Lancement en cours: cache non vide")
    hub = Path(storage) / "hub"
    removed = freed = 0
    if hub.exists():
        for d in [p for p in hub.iterdir() if p.is_dir()]:
            freed += sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
            shutil.rmtree(d, ignore_errors=True)
            removed += 1
    return {"removed": removed, "freed_mb": round(freed / 1_048_576)}


def _check_disk(storage):
    Path(storage).mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(storage).free < 1_000_000_000:
        raise RuntimeError("Espace disque insuffisant (<1 Go)")


def _openscad_exe():
    candidates = [
        Path(r"C:\Program Files\OpenSCAD\openscad.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "OpenSCAD" / "openscad.exe",
    ]
    return next((p for p in candidates if p.exists()), None)


def _freecad_exe():
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "FreeCAD" / "bin" / "freecad.exe",
        Path(r"C:\Program Files\FreeCAD 26.3\bin\freecad.exe"),
    ]
    candidates += sorted(Path(r"C:\Program Files").glob("FreeCAD*/bin/freecad.exe"))
    return next((p for p in candidates if p.exists()), None)


def _librecad_exe():
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "LibreCAD" / "LibreCAD.exe",
        Path(r"C:\Program Files\LibreCAD\LibreCAD.exe"),
    ]
    return next((p for p in candidates if p.exists()), None)


def _solvespace_exe():
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "SolveSpace" / "solvespace.exe",
        Path(r"C:\Program Files\SolveSpace\solvespace.exe"),
    ]
    return next((p for p in candidates if p.exists()), None)


def _mayo_exe():
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Mayo" / "mayo.exe",
        Path(r"C:\Program Files\Mayo\mayo.exe"),
    ]
    return next((p for p in candidates if p.exists()), None)


def _dune3d_exe():
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "dune3d" / "dune3d.exe",
        Path(r"C:\Program Files\dune3d\dune3d.exe"),
    ]
    return next((p for p in candidates if p.exists()), None)


def _obdium_exe():
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "obdium" / "obdium.exe",
        Path(r"C:\Program Files\obdium\obdium.exe"),
    ]
    return next((p for p in candidates if p.exists()), None)


def _forgent_exe():
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Forgent3D" / "Forgent3D.exe",
        Path(r"C:\Program Files\Forgent3D\Forgent3D.exe"),
    ]
    return next((p for p in candidates if p.exists()), None)


def _opencadstudio_exe():
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "OpenCADStudio" / "OpenCADStudio.exe",
        Path(r"C:\Program Files\OpenCADStudio\OpenCADStudio.exe"),
    ]
    return next((p for p in candidates if p.exists()), None)


def _ensure_app(app_name, log_path, db_path, job_id, storage):
    if app_name == "openscad":
        return _ensure_openscad(log_path, db_path, job_id, storage)
    if app_name == "freecad":
        return _ensure_freecad(log_path, db_path, job_id, storage)
    if app_name == "librecad":
        return _ensure_librecad(log_path, db_path, job_id, storage)
    if app_name == "solvespace":
        return _ensure_solvespace(log_path, db_path, job_id, storage)
    if app_name == "mayo":
        return _ensure_mayo(log_path, db_path, job_id, storage)
    if app_name == "dune3d":
        return _ensure_dune3d(log_path, db_path, job_id, storage)
    if app_name == "obdium":
        return _ensure_obdium(log_path, db_path, job_id, storage)
    if app_name == "forgent3d":
        return _ensure_forgent(log_path, db_path, job_id, storage)
    if app_name == "opencadstudio":
        return _ensure_opencadstudio(log_path, db_path, job_id, storage)
    if app_name == "leocad":
        return _ensure_leocad(log_path, storage)
    if app_name in BUILD_APPS:
        return _ensure_build_app(app_name, log_path, storage)
    if app_name in PORTABLE_APPS:
        return _ensure_portable(app_name, log_path, db_path, job_id, storage)
    raise RuntimeError(f"Application inconnue: {app_name}")


PORTABLE_APPS = {
    "cadcraft": {
        "target": "cadcraft",
        "exe": "cadcraft.exe",
        "archive": "cadcraft.zip",
        "url": "https://github.com/storytold/cadcraft/releases/download/v0.21.0/"
               "cadcraft-0.21.0-windows-x64-portable.zip",
    },
    "solidcraft": {
        "target": "solidcraft",
        "exe": "solidcraft.exe",
        "archive": "solidcraft.zip",
        "url": "https://github.com/tangency-labs/solidcraft/releases/download/v0.61.0/"
               "solidcraft-0.61.0-windows-x64-portable.zip",
    },
    "cqeditor": {
        "target": "CQ-editor",
        "exe": "CQ-editor.exe",
        "archive": "cqeditor.zip",
        "url": "https://github.com/CadQuery/CQ-editor/releases/download/0.7.0/"
               "CQ-editor-windows-x86_64.exe.zip",
    },
    "mitcad": {
        "target": "Mitcad",
        "exe": "mitcad.exe",
        "archive": "mitcad.zip",
        "url": "https://github.com/mitcad/Mitcad/releases/download/v0.87.0/"
               "mitcad-0.87.0-windows-x64.zip",
    },
    "soma": {
        "target": "SOMA",
        "exe": "SOMA.exe",
        "archive": "soma.zip",
        "url": "https://github.com/Kai-Jungsthoefel/SOMA/releases/download/v1.1.0/"
               "SOMA-1.1.0-win-x64.zip",
    },
    "librepcb": {
        "target": "LibrePCB",
        "exe": "bin\\librepcb.exe",
        "archive": "librepcb.zip",
        "url": LIBREPCB_ZIP_URL,
    },
    "candevstudio": {
        "target": "CANdevStudio",
        "exe": "CANdevStudio.exe",
        "archive": "candevstudio.7z",
        "url": CANDEV_7Z_URL,
        "extract": "7z",
    },
    "qcad": {
        "target": "QCAD",
        "exe": "qcad.exe",
        "archive": "qcad.zip",
        "url": QCAD_ZIP_URL,
    },
}


BUILD_APPS = {
    "fornjot": {
        "url": "https://github.com/hannobraun/fornjot.git",
        "dir": "fornjot",
        "setup": [["cargo", "build", "-p", "star", "--release"]],
        "exe": "target/release/star.exe",
    },
}


WEB_APPS = {
    "openscad-playground": {
        "url": "https://github.com/openscad/openscad-playground.git",
        "dir": "web_openscad-playground",
        "libs_env": {"LIBS_BUILD_MODE": "wasm"},
    },
    "chili3d": {
        "url": "https://github.com/xiangechen/chili3d.git",
        "dir": "web_chili3d",
        "build": [
            ["npx", "rspack", "build"],
            ["node", "scripts/build-plugins.mjs"],
            ["node", "scripts/finalize-pwa.mjs"],
        ],
    },
    "Astral3D": {
        "url": "https://github.com/mlt131220/Astral3D.git",
        "dir": "web_Astral3D",
        "pkg_manager": "pnpm",
        "patches": [
            [
                "packages/sdk/lib/core/loader/Package.ts",
                "let json: GroupJson;",
                "let json: GroupJson = undefined as unknown as GroupJson;",
            ],
        ],
        "build": [["pnpm", "editor:build"]],
        "dist": "packages/editor/dist",
    },
    "CADmium": {
        "url": "https://github.com/CADmium-Co/CADmium.git",
        "dir": "web_CADmium",
        "pkg_manager": "pnpm",
        "rust": True,
        "rust_toolchain": "1.75.0",
        "rust_dir": "packages/cadmium",
        "build": [["pnpm", "build"]],
        "dist": "applications/web/dist",
    },
}

def web_dist(storage, app):
    spec = WEB_APPS.get(app)
    if not spec:
        return None
    dist = Path(storage) / "hub" / spec["dir"] / spec.get("dist", "dist")
    return dist if (dist / spec.get("entry", "index.html")).exists() else None


SERVER_APPS = {
    "PrintLab": {
        "url": "https://github.com/AFangTeam/PrintLab.git",
        "dir": "web_PrintLab",
        "setup": [["{python}", "-X", "utf8", "scripts/setup.py"]],
        "start": ["{dir}/Runtime/venv/Scripts/python.exe", "-X", "utf8",
                  "Harness/serve.py", "studio", "--port", "{port}"],
        "env": {"PRINTLAB_ROOT": "{dir}"},
    },
    "PascalEditor": {
        "url": "https://github.com/pascalorg/editor.git",
        "dir": "web_PascalEditor",
        "patches": [
            [
                "apps/editor/app/globals.css",
                '@import "@pascal-app/viewer/ui/theme.css";',
                '@import "../../../packages/viewer/dist/ui/theme.css";',
            ],
        ],
        "setup": [
            ["{python}", "-c", "from pathlib import Path; Path('.env.local').touch()"],
            ["{bun}", "install"],
            ["{bun}", "run", "build"],
        ],
        "start": ["{bun}", "x", "next", "start", "-p", "{port}"],
        "start_cwd": "apps/editor",
    },
}

BUN_ZIP_URL = (
    "https://github.com/oven-sh/bun/releases/latest/download/bun-windows-x64.zip"
)


def _ensure_bun(storage, log_path):
    exe = Path(storage) / "hub" / "tools" / "bun" / "bun.exe"
    if exe.exists():
        return exe
    archive = Path(storage) / "downloads" / "bun.zip"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {BUN_ZIP_URL}")
        urllib.request.urlretrieve(BUN_ZIP_URL, archive)
    exe.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(exe.parent)
    nested = exe.parent / "bun-windows-x64" / "bun.exe"
    if nested.exists():
        shutil.move(str(nested), str(exe))
        shutil.rmtree(nested.parent, ignore_errors=True)
    if not exe.exists():
        raise RuntimeError("bun.exe absent apres extraction")
    return exe


UV_ZIP_URL = (
    "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
)


def _ensure_uv(storage, log_path):
    exe = Path(storage) / "hub" / "tools" / "uv" / "uv.exe"
    if exe.exists():
        return exe
    archive = Path(storage) / "downloads" / "uv.zip"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {UV_ZIP_URL}")
        urllib.request.urlretrieve(UV_ZIP_URL, archive)
    exe.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(exe.parent)
    if not exe.exists():
        raise RuntimeError("uv.exe absent apres extraction")
    return exe


MINGW_7Z_URL = (
    "https://github.com/brechtsanders/winlibs_mingw/releases/download/"
    "16.2.0posix-23.1.3-14.0.0-ucrt-r3/"
    "winlibs-x86_64-posix-seh-gcc-16.2.0-mingw-w64ucrt-14.0.0-r3.7z"
)
SEVENZR_URL = "https://www.7-zip.org/a/7zr.exe"
RUSTUP_INIT_URL = (
    "https://static.rust-lang.org/rustup/dist/x86_64-pc-windows-gnu/rustup-init.exe"
)
WASM_PACK_URL = (
    "https://github.com/wasm-bindgen/wasm-pack/releases/download/v0.15.1/"
    "wasm-pack-v0.15.1-x86_64-pc-windows-msvc.tar.gz"
)


def _ensure_wasm_pack(storage, log_path):
    target = Path(storage) / "hub" / "tools" / "wasm-pack"
    exe = target / "wasm-pack.exe"
    if exe.exists():
        return target
    archive = Path(storage) / "downloads" / "wasm-pack.tar.gz"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {WASM_PACK_URL}")
        urllib.request.urlretrieve(WASM_PACK_URL, archive)
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as bundle:
        for member in bundle.getmembers():
            name = Path(member.name)
            if len(name.parts) == 2:
                bundle.extract(member, target)
    inner = target / "wasm-pack-v0.15.1-x86_64-pc-windows-msvc"
    if inner.exists():
        for item in inner.iterdir():
            shutil.move(str(item), str(target / item.name))
        shutil.rmtree(inner, ignore_errors=True)
    if not exe.exists():
        raise RuntimeError("wasm-pack.exe absent apres extraction")
    return target


def _ensure_7zr(storage, log_path):
    exe = Path(storage) / "hub" / "tools" / "7zr.exe"
    if not exe.exists():
        exe.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {SEVENZR_URL}")
        urllib.request.urlretrieve(SEVENZR_URL, exe)
    return exe


def _ensure_mingw(storage, log_path):
    bin_dir = Path(storage) / "hub" / "tools" / "mingw" / "mingw64" / "bin"
    if (bin_dir / "as.exe").exists():
        return bin_dir
    sevenzr = _ensure_7zr(storage, log_path)
    archive = Path(storage) / "downloads" / "mingw.7z"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {MINGW_7Z_URL}")
        urllib.request.urlretrieve(MINGW_7Z_URL, archive)
    _log(log_path, "Extraction MinGW-w64 (7zr)")
    _run_cmd(
        [str(sevenzr), "x", "-y", f"-o{bin_dir.parent.parent}", str(archive)],
        log_path,
    )
    if not (bin_dir / "as.exe").exists():
        raise RuntimeError("as.exe absent apres extraction MinGW")
    return bin_dir


def _ensure_rust(storage, log_path):
    rustup_home = Path(storage) / "hub" / "tools" / "rustup"
    cargo_home = Path(storage) / "hub" / "tools" / "cargo"
    env = dict(os.environ, RUSTUP_HOME=str(rustup_home), CARGO_HOME=str(cargo_home))
    cargo = cargo_home / "bin" / "cargo.exe"
    if not cargo.exists():
        init = Path(storage) / "hub" / "tools" / "rust" / "rustup-init.exe"
        if not init.exists():
            init.parent.mkdir(parents=True, exist_ok=True)
            _log(log_path, f"Telechargement {RUSTUP_INIT_URL}")
            urllib.request.urlretrieve(RUSTUP_INIT_URL, init)
        _log(log_path, "rustup-init -y (toolchain gnu, profil minimal)")
        _run_cmd(
            [str(init), "-y", "--no-modify-path", "--profile", "minimal",
             "--default-toolchain", "stable"],
            log_path, env=env,
        )
    if not cargo.exists():
        raise RuntimeError("cargo.exe absent apres rustup-init")
    return cargo, env


def _ensure_build_app(app, log_path, storage):
    spec = BUILD_APPS[app]
    root = Path(storage) / "hub" / spec["dir"]
    if not (root / ".git").exists():
        root.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Clone {spec['url']}")
        _run_cmd(
            [shutil.which("git") or "git", "clone", "--depth", "1",
             spec["url"], str(root)],
            log_path,
        )
    mingw_bin = _ensure_mingw(storage, log_path)
    cargo, env = _ensure_rust(storage, log_path)
    env["PATH"] = f"{mingw_bin};{cargo.parent};{env.get('PATH', '')}"
    for cmd in spec["setup"]:
        args = [str(cargo) if a == "cargo" else a for a in cmd]
        _run_cmd(args, log_path, cwd=root, env=env)
    exe = root / spec["exe"]
    if not exe.exists():
        raise RuntimeError(f"Binaire absent apres build: {exe}")
    return exe


def _server_cmd(cmd, dest, storage, log_path, port=None):
    bun = _ensure_bun(storage, log_path) if any("{bun}" in c for c in cmd) else None
    out = []
    for part in cmd:
        part = part.replace("{python}", sys.executable)
        part = part.replace("{dir}", str(dest))
        if bun is not None:
            part = part.replace("{bun}", str(bun))
        if port is not None:
            part = part.replace("{port}", str(port))
        out.append(part)
    return out


def _ensure_server(app, storage, log_path):
    spec = SERVER_APPS[app]
    dest = Path(storage) / "hub" / spec["dir"]
    marker = dest / ".server.installed"
    if marker.exists():
        return dest
    if not (dest / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            shutil.rmtree(dest)
        _log(log_path, f"Clone {spec['url']}")
        _run_cmd(["git", "clone", "--depth", "1", spec["url"], str(dest)], log_path)
    for rel, old, new in spec.get("patches", []):
        path = dest / rel
        text = path.read_text(encoding="utf-8")
        if old in text:
            path.write_text(text.replace(old, new, 1), encoding="utf-8")
            _log(log_path, f"Patch applique: {rel}")
    cmds = spec["setup"] + [spec["start"]]
    env = None
    if any("{bun}" in part for cmd in cmds for part in cmd):
        bun_dir = _ensure_bun(storage, log_path).parent
        env = dict(os.environ)
        env["PATH"] = str(bun_dir) + os.pathsep + env.get("PATH", "")
    for cmd in spec["setup"]:
        resolved = _server_cmd(cmd, dest, storage, log_path)
        _log(log_path, " ".join(cmd))
        _run_cmd(resolved, log_path, cwd=str(dest), env=env)
    marker.write_text("ok", encoding="utf-8")
    return dest


def _launch_server(app, storage, log_path):
    dest = _ensure_server(app, storage, log_path)
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    finally:
        sock.close()
    cmd = _server_cmd(SERVER_APPS[app]["start"], dest, storage, log_path, port)
    env = dict(os.environ)
    if any("{bun}" in part for part in SERVER_APPS[app]["start"]):
        bun_dir = _ensure_bun(storage, log_path).parent
        env["PATH"] = str(bun_dir) + os.pathsep + env.get("PATH", "")
    for key, value in SERVER_APPS[app].get("env", {}).items():
        env[key] = value.replace("{dir}", str(dest))
    cwd = dest / SERVER_APPS[app].get("start_cwd", "")
    _log(log_path, f"Serveur {app} sur le port {port}")
    proc = subprocess.Popen(
        cmd, cwd=str(cwd), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}/"
    deadline = time.time() + 90
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    break
        except Exception:
            time.sleep(1)
    else:
        raise RuntimeError(f"{app} ne repond pas (port {port})")
    webbrowser.open(url)
    return proc, url


CLI_APPS = {
    "partcad": {"pip": "partcad", "cmd": "pc"},
    "kicost": {"pip": "kicost", "cmd": "kicost"},
    "elm327": {"pip": "ELM327-emulator", "cmd": "elm"},
    "onshape-to-robot": {"pip": "onshape-to-robot", "cmd": "onshape-to-robot"},
    "atopile": {"pip": "atopile", "cmd": "ato"},
}

LIB_APPS = {
    "SolidCode/SolidPython": {
        "pip": "solidpython", "import": "solid", "extra": ["setuptools<81"],
    },
    "orbingol/NURBS-Python": {"pip": "geomdl", "import": "geomdl"},
    "CadQuery/cadquery": {
        "pip": "cadquery==2.8.0", "import": "cadquery",
        "extra": ["cadquery-ocp==7.9.3.1.1", "cadquery-ocp-proxy==7.9.3.1.1"],
    },
    "gumyr/build123d": {"pip": "build123d==0.12.0", "import": "build123d"},
    "gdsfactory/gdsfactory": {"pip": "gdsfactory", "import": "gdsfactory"},
    "heitzmann/gdspy": {"pip": "gdspy", "import": "gdspy"},
    "pylessard/python-udsoncan": {"pip": "udsoncan", "import": "udsoncan"},
    "commaai/opendbc": {"pip": "opendbc", "import": "opendbc"},
    "linklayer/pyvit": {"pip": "pyvit", "import": "pyvit"},
    "Sandflow-ai/sand3d": {"pip": "sand3d", "import": "sand3d", "python": "3.13"},
}

NPM_CLI_APPS = {
    "tscircuit/tscircuit": {
        "pkg": "@tscircuit/cli",
        "extra": ["tsx"],
        "cmd": "tsci",
        "entry": "node_modules/@tscircuit/cli/dist/cli/main.js",
    },
}

NODE_LIBS = {
    "OpenGeometry-io/OpenGeometry": {"pkg": "opengeometry"},
}


def _cli_venv(storage):
    return Path(storage) / "hub" / "cli" / "venv"


def _ensure_cli(app, storage, log_path):
    spec = CLI_APPS[app]
    venv = _cli_venv(storage)
    venv_py = venv / "Scripts" / "python.exe"
    if not venv_py.exists():
        _log(log_path, f"Creation venv CLI {venv}")
        _run_cmd([sys.executable, "-m", "venv", str(venv)], log_path)
    marker = venv / f".{app}.installed"
    if not marker.exists():
        _log(log_path, f"pip install {spec['pip']}")
        _run_cmd([str(venv_py), "-m", "pip", "install", spec["pip"]], log_path)
        marker.write_text("ok", encoding="utf-8")
    return venv


def _launch_cli(app, storage, log_path):
    spec = CLI_APPS[app]
    venv = _ensure_cli(app, storage, log_path)
    workspace = Path(storage) / "hub" / "cli" / "workspace" / app
    workspace.mkdir(parents=True, exist_ok=True)
    activate = venv / "Scripts" / "activate.bat"
    line = f'cd /d "{workspace}" && call "{activate}" && {spec["cmd"]}'
    _log(log_path, f"Terminal: {spec['cmd']}")
    return subprocess.Popen(
        ["cmd", "/k", line],
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010),
    )


def _ensure_lib(app, storage, log_path):
    spec = LIB_APPS[app]
    if spec.get("python"):
        return _ensure_lib_venv(app, storage, log_path)
    venv = _cli_venv(storage)
    venv_py = venv / "Scripts" / "python.exe"
    if not venv_py.exists():
        _log(log_path, f"Creation venv CLI {venv}")
        _run_cmd([sys.executable, "-m", "venv", str(venv)], log_path)
    marker = venv / f".lib.{app.replace('/', '_')}.installed"
    if not marker.exists():
        pkgs = [spec["pip"], *spec.get("extra", [])]
        _log(log_path, f"pip install {' '.join(pkgs)}")
        _run_cmd([str(venv_py), "-m", "pip", "install", *pkgs], log_path)
        marker.write_text("ok", encoding="utf-8")
    return venv


def _ensure_lib_venv(app, storage, log_path):
    spec = LIB_APPS[app]
    venv = Path(storage) / "hub" / "lib" / app.replace("/", "_") / "venv"
    venv_py = venv / "Scripts" / "python.exe"
    marker = venv / f".lib.{spec['import']}.installed"
    if marker.exists():
        return venv
    uv = _ensure_uv(storage, log_path)
    if not venv_py.exists():
        _log(log_path, f"uv venv Python {spec['python']} ({venv})")
        _run_cmd([str(uv), "venv", "--python", spec["python"], str(venv)], log_path)
    pkgs = [spec["pip"], *spec.get("extra", [])]
    _log(log_path, f"uv pip install {' '.join(pkgs)}")
    _run_cmd([str(uv), "pip", "install", "--python", str(venv_py), *pkgs], log_path)
    marker.write_text("ok", encoding="utf-8")
    return venv


def _launch_lib(app, storage, log_path):
    spec = LIB_APPS[app]
    venv = _ensure_lib(app, storage, log_path)
    venv_py = venv / "Scripts" / "python.exe"
    workspace = Path(storage) / "hub" / "cli" / "workspace" / app.replace("/", "_")
    workspace.mkdir(parents=True, exist_ok=True)
    banner = (
        f"import {spec['import']}; "
        f"print('{spec['import']} pret - REPL Python, tapez vos scripts.')"
    )
    line = f'cd /d "{workspace}" && "{venv_py}" -i -c "{banner}"'
    _log(log_path, f"Terminal Python: {spec['import']}")
    return subprocess.Popen(
        ["cmd", "/k", line],
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010),
    )


def _npm_hub_dir(storage):
    d = Path(storage) / "hub" / "npm"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ensure_npm_cli(app, storage, log_path):
    spec = NPM_CLI_APPS[app]
    prefix = _npm_hub_dir(storage)
    marker = prefix / f".cli.{app.replace('/', '_')}.installed"
    if not marker.exists():
        npm = shutil.which("npm")
        if not npm:
            raise RuntimeError("npm absent (Node.js requis)")
        pkgs = [spec["pkg"], *spec.get("extra", [])]
        _log(log_path, f"npm install --prefix {prefix} {' '.join(pkgs)}")
        _run_cmd([npm, "install", "--no-audit", "--no-fund", "--prefix", str(prefix), *pkgs], log_path)
        marker.write_text("ok", encoding="utf-8")
    return prefix


def _launch_npm_cli(app, storage, log_path):
    spec = NPM_CLI_APPS[app]
    prefix = _ensure_npm_cli(app, storage, log_path)
    entry = prefix / spec["entry"]
    if not entry.exists():
        raise RuntimeError(f"Entree CLI introuvable: {entry}")
    tsx_loader = prefix / "node_modules" / "tsx" / "dist" / "loader.mjs"
    if not tsx_loader.exists():
        raise RuntimeError(f"tsx absent: {tsx_loader}")
    bindir = prefix / "bin"
    bindir.mkdir(exist_ok=True)
    shim = bindir / f"{spec['cmd']}.cmd"
    tsx_url = "file:///" + tsx_loader.as_posix()
    shim.write_text(
        "@echo off\r\n"
        f'node --import "{tsx_url}" "%~dp0..\\{spec["entry"].replace("/", chr(92))}" %*\r\n',
        encoding="ascii",
    )
    workspace = Path(storage) / "hub" / "cli" / "workspace" / app.replace("/", "_")
    workspace.mkdir(parents=True, exist_ok=True)
    line = (
        f'set "PATH={bindir};%PATH%" && cd /d "{workspace}"'
        f' && {spec["cmd"]} --help'
    )
    _log(log_path, f"Terminal npm: {spec['cmd']} (tapez {spec['cmd']} pour l aide)")
    return subprocess.Popen(
        ["cmd", "/k", line],
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010),
    )


def _ensure_node_lib(app, storage, log_path):
    spec = NODE_LIBS[app]
    prefix = _npm_hub_dir(storage)
    marker = prefix / f".nodelib.{app.replace('/', '_')}.installed"
    if not marker.exists():
        npm = shutil.which("npm")
        if not npm:
            raise RuntimeError("npm absent (Node.js requis)")
        pkgs = [spec["pkg"], *spec.get("extra", [])]
        _log(log_path, f"npm install --prefix {prefix} {' '.join(pkgs)}")
        _run_cmd([npm, "install", "--no-audit", "--no-fund", "--prefix", str(prefix), *pkgs], log_path)
        marker.write_text("ok", encoding="utf-8")
    return prefix


def _launch_node_lib(app, storage, log_path):
    spec = NODE_LIBS[app]
    prefix = _ensure_node_lib(app, storage, log_path)
    if not (prefix / "node_modules" / spec["pkg"]).exists():
        raise RuntimeError(f"Paquet npm absent: {spec['pkg']}")
    prelude = (
        f"import('{spec['pkg']}').then(m => {{ globalThis.cad = m; "
        f"console.log('{spec['pkg']} pret - REPL Node, globalThis.cad = module'); }}).catch(e => console.error(e))"
    )
    line = f'cd /d "{prefix}" && node -i -e "{prelude}"'
    _log(log_path, f"Terminal Node: {spec['pkg']}")
    return subprocess.Popen(
        ["cmd", "/k", line],
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010),
    )


BLENDER_ADDONS = {
    "nortikin/sverchok": {
        "repo": "https://github.com/nortikin/sverchok.git",
        "addon": "sverchok",
        "module": "sverchok",
    },
    "egtwobits/mesh_mesh_align_plus": {
        "repo": "https://github.com/egtwobits/mesh_mesh_align_plus.git",
        "addon": "mesh_mesh_align_plus",
        "module": "mesh_mesh_align_plus",
        "subdir": "mesh_mesh_align_plus",
    },
}


def _blender_base():
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Blender"
    return base


def _blender_exe():
    base = _blender_base()
    if not base.is_dir():
        return None
    for hit in sorted(base.rglob("blender.exe")):
        return hit
    return None


def _ensure_blender(storage, log_path):
    exe = _blender_exe()
    if exe:
        return exe
    archive = Path(storage) / "downloads" / "blender.zip"
    if not archive.exists():
        _log(log_path, "Telechargement Blender")
        _run_cmd(["curl", "-sL", "-o", str(archive), BLENDER_ZIP_URL], log_path)
    tmp = Path(storage) / "hub" / "blender_tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    _log(log_path, "Extraction Blender")
    with zipfile.ZipFile(archive) as zf:
        zf.extractall(tmp)
    roots = [p for p in tmp.iterdir() if (p / "blender.exe").exists()]
    if not roots:
        raise RuntimeError("blender.exe absent de l archive")
    base = _blender_base()
    if base.exists():
        shutil.rmtree(base)
    base.parent.mkdir(parents=True, exist_ok=True)
    roots[0].rename(base)
    shutil.rmtree(tmp, ignore_errors=True)
    exe = _blender_exe()
    if not exe:
        raise RuntimeError("Installation Blender incomplete")
    return exe


def _blender_addons_dir(blender_exe):
    exe = Path(blender_exe)
    versions = sorted(
        (p for p in exe.parent.iterdir() if p.is_dir() and (p / "scripts" / "addons").is_dir()),
        key=lambda p: p.name, reverse=True,
    )
    if versions:
        return versions[0] / "scripts" / "addons"
    target = exe.parent / "portable" / "scripts" / "addons"
    target.mkdir(parents=True, exist_ok=True)
    return target


def install_blender_addon(repo, storage, log_path):
    spec = BLENDER_ADDONS[repo["full_name"]]
    exe = _ensure_blender(storage, log_path)
    addons = _blender_addons_dir(exe)
    dest = addons / spec["addon"]
    if not dest.exists():
        if spec.get("subdir"):
            tmp = addons / f".clone_{spec['addon']}"
            if tmp.exists():
                shutil.rmtree(tmp)
            _log(log_path, f"git clone {spec['repo']}")
            _run_cmd(["git", "clone", "--depth", "1", spec["repo"], str(tmp)], log_path)
            shutil.move(str(tmp / spec["subdir"]), str(dest))
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            _log(log_path, f"git clone {spec['repo']}")
            _run_cmd(["git", "clone", "--depth", "1", spec["repo"], str(dest)], log_path)
    probe = (
        "import bpy; "
        f"r = bpy.ops.preferences.addon_enable(module='{spec['module']}'); "
        "print('ADDON_ENABLED', r == {'FINISHED'})"
    )
    _run_cmd([str(exe), "--background", "--python-expr", probe], log_path)
    return exe, dest


def _launch_blender(repo, storage, log_path):
    spec = BLENDER_ADDONS[repo["full_name"]]
    exe, addon_dir = install_blender_addon(repo, storage, log_path)
    _log(log_path, "Blender lance")
    proc = subprocess.Popen(
        [str(exe), "--python-expr",
         f"import bpy; bpy.ops.preferences.addon_enable(module='{spec['module']}')"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return proc, addon_dir


JUPYTER_APPS = {
    "bernhard-42/jupyter-cadquery": {
        "pkgs": [
            "jupyterlab", "jupyter-cadquery",
            "cadquery==2.8.0",
            "cadquery-ocp==7.9.3.1.1", "cadquery-ocp-proxy==7.9.3.1.1",
        ],
    },
}


def _ensure_jupyter(app, storage, log_path):
    spec = JUPYTER_APPS[app]
    venv = _cli_venv(storage)
    venv_py = venv / "Scripts" / "python.exe"
    if not venv_py.exists():
        _log(log_path, f"Creation venv CLI {venv}")
        _run_cmd([sys.executable, "-m", "venv", str(venv)], log_path)
    marker = venv / f".jupyter.{app.replace('/', '_')}.installed"
    if not marker.exists():
        _log(log_path, f"pip install {' '.join(spec['pkgs'])}")
        _run_cmd([str(venv_py), "-m", "pip", "install", *spec["pkgs"]], log_path)
        marker.write_text("ok", encoding="utf-8")
    return venv_py


def _launch_jupyter(app, storage, log_path):
    venv_py = _ensure_jupyter(app, storage, log_path)
    workspace = Path(storage) / "hub" / "jupyter" / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    finally:
        sock.close()
    token = secrets.token_urlsafe(16)
    cmd = [
        str(venv_py), "-m", "jupyter", "lab", "--no-browser",
        f"--port={port}", "--ServerApp.ip=127.0.0.1",
        f"--ServerApp.token={token}", "--ServerApp.password=",
        f"--ServerApp.root_dir={workspace}",
    ]
    _log(log_path, f"JupyterLab sur le port {port}")
    proc = subprocess.Popen(
        cmd, cwd=str(workspace),
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010),
    )
    status_url = f"http://127.0.0.1:{port}/api/status?token={token}"
    deadline = time.time() + 40
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(status_url, timeout=2) as resp:
                if resp.status == 200:
                    break
        except Exception:
            time.sleep(1)
    else:
        raise RuntimeError(f"JupyterLab ne repond pas (port {port})")
    url = f"http://127.0.0.1:{port}/lab?token={token}"
    webbrowser.open(url)
    return proc, url


FREECAD_ADDONS = {
    "realthunder/FreeCAD_assembly3": "FreeCAD_assembly3",
    "jaheyns/CfdOF": "CfdOF",
    "ghbalf/freecad-ai": "freecad-ai",
    "easyw/kicadStepUpMod": "kicadStepUpMod",
    "Stu142/FreeCAD-Gridfinity-Workbench": "FreeCAD-Gridfinity-Workbench",
}


def _freecad_mod_dir():
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise RuntimeError("APPDATA introuvable")
    base = Path(appdata) / "FreeCAD"
    if not base.is_dir():
        raise RuntimeError("FreeCAD absent (%APPDATA%\\FreeCAD introuvable)")
    versioned = sorted(
        (p for p in base.iterdir() if p.is_dir() and (p / "Mod").is_dir()),
        key=lambda p: p.name,
        reverse=True,
    )
    if not versioned:
        raise RuntimeError("FreeCAD absent (aucun dossier Mod)")
    return versioned[0] / "Mod"


def install_freecad_addon(repo, log_path):
    dest = _freecad_mod_dir() / FREECAD_ADDONS[repo["full_name"]]
    if dest.exists():
        return dest
    url = repo.get("html_url") or f"https://github.com/{repo['full_name']}.git"
    _log(log_path, f"Clone addon {url} -> {dest}")
    _run_cmd(["git", "clone", "--depth", "1", url, str(dest)], log_path)
    return dest


MCP_APPS = {
    "neka-nat/freecad-mcp": {
        "server": "freecad",
        "command": ["uvx", "freecad-mcp"],
        "needs": "FreeCAD installe (uvx telecharge le serveur)",
    },
    "U-C4N/Autocad-MCP": {
        "server": "autocad",
        "command": ["uvx", "--from", "autocad-mcp-pro", "autocad-mcp"],
        "env": {"AUTOCAD_MCP_BACKEND": "ezdxf"},
        "needs": "backend ezdxf portable, AutoCAD non requis",
    },
    "puran-water/autocad-mcp": {
        "server": "autocad-mcp",
        "command": ["uvx", "--from",
                    "git+https://github.com/puran-water/autocad-mcp",
                    "python", "-m", "autocad_mcp"],
        "env": {"AUTOCAD_MCP_BACKEND": "ezdxf"},
        "needs": "backend ezdxf headless (matplotlib), AutoCAD non requis",
    },
    "armpro24-blip/cad-cae-copilot": {
        "server": "aieng",
        "command": [
            "uvx", "--from",
            "aieng-workbench-mcp[full] @ git+https://github.com/armpro24-blip/cad-cae-copilot.git@v0.1.0-alpha.4#subdirectory=aieng-ui/backend",
            "--with",
            "aieng-format @ git+https://github.com/armpro24-blip/cad-cae-copilot.git@v0.1.0-alpha.4#subdirectory=aieng",
            "aieng-workbench-mcp",
        ],
        "needs": "premier uvx long (build OCP via build123d), sans cle API",
    },
}


def _mcp_venv(storage):
    return Path(storage) / "hub" / "mcp" / "venv"


def _ensure_mcp(storage, log_path):
    venv = _mcp_venv(storage)
    venv_py = venv / "Scripts" / "python.exe"
    if not venv_py.exists():
        _log(log_path, f"Creation venv MCP {venv}")
        _run_cmd([sys.executable, "-m", "venv", str(venv)], log_path)
    marker = venv / ".uv.installed"
    if not marker.exists():
        _log(log_path, "pip install uv (fournit uvx)")
        _run_cmd([str(venv_py), "-m", "pip", "install", "uv"], log_path)
        marker.write_text("ok", encoding="utf-8")
    return venv


def _uvx_exe(storage):
    exe = _mcp_venv(storage) / "Scripts" / "uvx.exe"
    if exe.exists():
        return str(exe)
    return shutil.which("uvx") or "uvx"


def write_mcp_config(repo, storage):
    spec = MCP_APPS.get(repo["full_name"])
    if not spec:
        raise RuntimeError("Pas de config MCP pour ce repo")
    cmd = list(spec["command"])
    if cmd[0] == "uvx":
        cmd[0] = _uvx_exe(storage)
    server = {"command": cmd[0], "args": cmd[1:]}
    if spec.get("env"):
        server["env"] = dict(spec["env"])
    out_dir = Path(storage) / "hub" / "mcp"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / (repo["full_name"].replace("/", "__") + ".mcp.json")
    payload = {"mcpServers": {spec["server"]: server}}
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


_ZIPTOOL = """import glob, os, sys, zipfile
args = sys.argv[1:]
recursive = junk = from_stdin = False
files = []
for a in args:
    if a == "-r":
        recursive = True
    elif a == "-j":
        junk = True
    elif a == "-@":
        from_stdin = True
    elif not a.startswith("-"):
        files.append(a)
archive, names = files[0], files[1:]
if from_stdin:
    names = [line.strip() for line in sys.stdin if line.strip()]
def expand(name):
    hits = glob.glob(name, recursive=True) if any(c in name for c in "*?[") else ([name] if os.path.exists(name) else [])
    for hit in hits:
        if os.path.isdir(hit) and recursive:
            for root, _, fs in os.walk(hit):
                for f in fs:
                    yield os.path.join(root, f)
        elif os.path.isfile(hit):
            yield hit
with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
    for name in names:
        for path in expand(name):
            bundle.write(path, os.path.basename(path) if junk else path.replace("\\\\", "/"))
"""


def _ensure_zip_shim(storage):
    tools = Path(storage) / "hub" / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    tool = tools / "ziptool.py"
    if not tool.exists():
        tool.write_text(_ZIPTOOL, encoding="utf-8")
    shim = tools / "zip.cmd"
    if not shim.exists():
        shim.write_text(f'@echo off\npy "{tool}" %*\n', encoding="utf-8")
    return tools


def _ensure_web(app, storage, log_path):
    dist = web_dist(storage, app)
    if dist:
        return dist
    spec = WEB_APPS[app]
    dest = Path(storage) / "hub" / spec["dir"]
    npm = shutil.which("npm")
    if not npm:
        raise RuntimeError("npm introuvable (Node.js requis)")
    if not (dest / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            shutil.rmtree(dest)
        _log(log_path, f"Clone {spec['url']}")
        _run_cmd(["git", "clone", "--depth", "1", spec["url"], str(dest)], log_path)
    build_env = None
    if spec.get("rust"):
        mingw_bin = _ensure_mingw(storage, log_path)
        cargo, rust_env = _ensure_rust(storage, log_path)
        wasm_pack = _ensure_wasm_pack(storage, log_path)
        toolchain = spec.get("rust_toolchain")
        if toolchain:
            rustup = cargo.parent / "rustup.exe"
            _run_cmd(
                [str(rustup), "toolchain", "install", toolchain, "--profile", "minimal"],
                log_path, env=rust_env,
            )
            _run_cmd(
                [str(rustup), "target", "add", "wasm32-unknown-unknown",
                 "--toolchain", toolchain],
                log_path, env=rust_env,
            )
            _run_cmd(
                [str(rustup), "override", "set", toolchain],
                log_path, cwd=str(dest / spec["rust_dir"]), env=rust_env,
            )
        build_env = dict(rust_env)
        build_env["PATH"] = (
            f"{wasm_pack};{mingw_bin};{cargo.parent};{rust_env.get('PATH', '')}"
        )
    if spec.get("pkg_manager") == "pnpm":
        pnpm = shutil.which("pnpm")
        if not pnpm:
            raise RuntimeError("pnpm introuvable (corepack enable requis)")
        _log(log_path, "pnpm install --frozen-lockfile")
        _run_cmd(
            [pnpm, "install", "--frozen-lockfile"], log_path,
            cwd=str(dest), env=build_env,
        )
    else:
        _log(log_path, "npm ci")
        _run_cmd(
            [npm, "ci", "--no-audit", "--no-fund"], log_path,
            cwd=str(dest), env=build_env,
        )
    for rel, old, new in spec.get("patches", []):
        path = Path(dest) / rel
        text = path.read_text(encoding="utf-8")
        if old in text:
            path.write_text(text.replace(old, new, 1), encoding="utf-8")
            _log(log_path, f"Patch applique: {rel}")
    npx = shutil.which("npx")
    if not npx:
        raise RuntimeError("npx introuvable (Node.js requis)")
    if spec.get("build"):
        for cmd in spec["build"]:
            exe = shutil.which(cmd[0]) or cmd[0]
            resolved = [exe] + list(cmd[1:])
            _log(log_path, " ".join(cmd))
            _run_cmd(resolved, log_path, cwd=str(dest), env=build_env)
    else:
        if spec.get("libs_env"):
            _log(log_path, "webpack --config webpack.libs.config.js")
            tools = _ensure_zip_shim(storage)
            libs_env = dict(os.environ)
            libs_env["PATH"] = str(tools) + os.pathsep + libs_env.get("PATH", "")
            libs_env.update(spec["libs_env"])
            _run_cmd(
                [npx, "webpack", "--config", "webpack.libs.config.js"],
                log_path, cwd=str(dest), env=libs_env,
            )
        _log(log_path, "webpack --mode=production")
        env = dict(os.environ, NODE_ENV="production")
        _run_cmd([npx, "webpack", "--mode=production"], log_path, cwd=str(dest), env=env)
    dist = web_dist(storage, app)
    if not dist:
        raise RuntimeError("Build web termine mais index.html absent")
    _log(log_path, f"Build web pret: {dist}")
    return dist


def _portable_exe(app):
    spec = PORTABLE_APPS[app]
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / spec["target"]
    direct = base / spec["exe"]
    if direct.exists():
        return direct
    if base.exists():
        for hit in sorted(base.rglob(spec["exe"])):
            return hit
    alt = Path(r"C:\Program Files") / spec["target"] / spec["exe"]
    return alt if alt.exists() else None


def _ensure_portable(app, log_path, db_path, job_id, storage):
    exe = _portable_exe(app)
    if exe:
        return exe
    archive = Path(storage) / "downloads" / PORTABLE_APPS[app]["archive"]
    if archive.exists():
        _log(log_path, f"{app} absent: installation depuis archive locale")
        _install_portable_zip(app, storage, log_path)
    else:
        _log(log_path, f"{app} absent: installation")
        try:
            _run_pterm(app, "install.json", log_path, db_path, job_id)
        except Exception as exc:
            _log(log_path, f"Pinokio indisponible ({exc}); installation portable")
            _install_portable_zip(app, storage, log_path)
    exe = _portable_exe(app)
    if not exe:
        raise RuntimeError(f"{app} introuvable apres installation")
    return exe


def _seven_zip_exe(storage):
    exe = Path(storage) / "hub" / "tools" / "7zr.exe"
    if not exe.exists():
        exe.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(SEVEN_ZR_URL, exe)
    return exe


def _leocad_exe():
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "LeoCAD" / "LeoCAD.exe",
        Path(r"C:\Program Files\LeoCAD\LeoCAD.exe"),
    ]
    return next((p for p in candidates if p.exists()), None)


def _ensure_leocad(log_path, storage):
    exe = _leocad_exe()
    if exe:
        return exe
    archive = Path(storage) / "downloads" / "leocad-setup.exe"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {LEOCAD_SETUP_URL}")
        urllib.request.urlretrieve(LEOCAD_SETUP_URL, archive)
    target = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "LeoCAD"
    _log(log_path, "Installation LeoCAD (NSIS silencieux, per-user)")
    _run_cmd([str(archive), "/S", f"/D={target}"], log_path)
    exe = _leocad_exe()
    if not exe:
        raise RuntimeError("LeoCAD introuvable apres installation")
    return exe


def _install_portable_zip(app, storage, log_path):
    spec = PORTABLE_APPS[app]
    programs = Path(os.environ["LOCALAPPDATA"]) / "Programs"
    programs.mkdir(parents=True, exist_ok=True)
    archive = Path(storage) / "downloads" / spec["archive"]
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {spec['url']}")
        urllib.request.urlretrieve(spec["url"], archive)
    tmp = programs / f"_hub_tmp_{spec['target']}"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    _log(log_path, f"Extraction {spec['archive']}")
    if spec.get("extract") == "7z":
        _run_cmd(
            [str(_seven_zip_exe(storage)), "x", "-y", f"-o{tmp}", str(archive)],
            log_path,
        )
    else:
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(tmp)
    entries = [e for e in tmp.iterdir() if not e.name.startswith("__MACOSX")]
    target = programs / spec["target"]
    if target.exists():
        shutil.rmtree(target)
    if len(entries) == 1 and entries[0].is_dir():
        entries[0].rename(target)
        shutil.rmtree(tmp, ignore_errors=True)
    else:
        tmp.rename(target)
    archive.unlink(missing_ok=True)
    _log(log_path, f"{app} installe: {target}")


def _ensure_freecad(log_path, db_path, job_id, storage):
    exe = _freecad_exe()
    if exe:
        return exe
    _log(log_path, "FreeCAD absent: installation")
    try:
        _run_pterm("freecad", "install.json", log_path, db_path, job_id)
    except Exception as exc:
        _log(log_path, f"Pinokio indisponible ({exc}); installation portable")
        _install_freecad_7z(storage, log_path)
    exe = _freecad_exe()
    if not exe:
        raise RuntimeError("FreeCAD introuvable apres installation")
    return exe


def _install_freecad_7z(storage, log_path):
    programs = Path(os.environ["LOCALAPPDATA"]) / "Programs"
    archive = Path(storage) / "downloads" / "FreeCAD.7z"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {FREE_CAD_URL}")
        urllib.request.urlretrieve(FREE_CAD_URL, archive)
    _log(log_path, "Extraction FreeCAD (tar/7z)")
    tar = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"
    _run_cmd([tar, "-xf", archive, "-C", programs], log_path)
    src = programs / FREE_CAD_ARCHIVE_DIR
    target = programs / "FreeCAD"
    if target.exists():
        shutil.rmtree(target)
    src.rename(target)
    archive.unlink(missing_ok=True)
    _log(log_path, f"FreeCAD portable installe: {target}")


def _ensure_librecad(log_path, db_path, job_id, storage):
    exe = _librecad_exe()
    if exe:
        return exe
    _log(log_path, "LibreCAD absent: installation")
    try:
        _run_pterm("librecad", "install.json", log_path, db_path, job_id)
    except Exception as exc:
        _log(log_path, f"Pinokio indisponible ({exc}); installation silencieuse")
        _install_librecad(storage, log_path)
    exe = _librecad_exe()
    if not exe:
        raise RuntimeError("LibreCAD introuvable apres installation")
    return exe


def _install_librecad(storage, log_path):
    archive = Path(storage) / "downloads" / "librecad-setup.exe"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {LIBRECAD_URL}")
        urllib.request.urlretrieve(LIBRECAD_URL, archive)
    target = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "LibreCAD"
    _run_cmd([archive, "/S", f"/D={target}"], log_path)
    archive.unlink(missing_ok=True)
    _log(log_path, f"LibreCAD installe: {target}")


def _ensure_solvespace(log_path, db_path, job_id, storage):
    exe = _solvespace_exe()
    if exe:
        return exe
    _log(log_path, "SolveSpace absent: installation")
    try:
        _run_pterm("solvespace", "install.json", log_path, db_path, job_id)
    except Exception as exc:
        _log(log_path, f"Pinokio indisponible ({exc}); installation portable")
        _install_solvespace(storage, log_path)
    exe = _solvespace_exe()
    if not exe:
        raise RuntimeError("SolveSpace introuvable apres installation")
    return exe


def _install_solvespace(storage, log_path):
    archive = Path(storage) / "downloads" / "solvespace.exe"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {SOLVESPACE_URL}")
        urllib.request.urlretrieve(SOLVESPACE_URL, archive)
    target = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "SolveSpace"
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(archive, target / "solvespace.exe")
    archive.unlink(missing_ok=True)
    _log(log_path, f"SolveSpace installe: {target}")


def _ensure_mayo(log_path, db_path, job_id, storage):
    exe = _mayo_exe()
    if exe:
        return exe
    _log(log_path, "Mayo absent: installation")
    try:
        _run_pterm("mayo", "install.json", log_path, db_path, job_id)
    except Exception as exc:
        _log(log_path, f"Pinokio indisponible ({exc}); installation portable")
        _install_mayo_zip(storage, log_path)
    exe = _mayo_exe()
    if not exe:
        raise RuntimeError("Mayo introuvable apres installation")
    return exe


def _install_mayo_zip(storage, log_path):
    programs = Path(os.environ["LOCALAPPDATA"]) / "Programs"
    archive = Path(storage) / "downloads" / "mayo.zip"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {MAYO_URL}")
        urllib.request.urlretrieve(MAYO_URL, archive)
    _log(log_path, "Extraction de Mayo")
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(programs)
    src = programs / MAYO_ARCHIVE_DIR
    target = programs / "Mayo"
    if target.exists():
        shutil.rmtree(target)
    src.rename(target)
    archive.unlink(missing_ok=True)
    _log(log_path, f"Mayo installe: {target}")


def _ensure_dune3d(log_path, db_path, job_id, storage):
    exe = _dune3d_exe()
    if exe:
        return exe
    _log(log_path, "dune3d absent: installation")
    try:
        _run_pterm("dune3d", "install.json", log_path, db_path, job_id)
    except Exception as exc:
        _log(log_path, f"Pinokio indisponible ({exc}); installation MSI per-user")
        _install_dune3d_msi(storage, log_path)
    exe = _dune3d_exe()
    if not exe:
        raise RuntimeError("dune3d introuvable apres installation")
    return exe


def _install_dune3d_msi(storage, log_path):
    programs = Path(os.environ["LOCALAPPDATA"]) / "Programs"
    archive = Path(storage) / "downloads" / "dune3d.msi"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {DUNE3D_MSI_URL}")
        urllib.request.urlretrieve(DUNE3D_MSI_URL, archive)
    target = programs / "dune3d"
    _log(log_path, f"Installation dune3d (per-user) dans {target}")
    _run_cmd(
        ["msiexec", "/i", str(archive), "/qn", "ALLUSERS=2", "MSIINSTALLPERUSER=1",
         f"INSTALLDIR={target}"],
        log_path,
    )
    archive.unlink(missing_ok=True)
    _log(log_path, f"dune3d installe: {target}")


def _ensure_obdium(log_path, db_path, job_id, storage):
    exe = _obdium_exe()
    if exe:
        return exe
    _log(log_path, "obdium absent: installation")
    try:
        _run_pterm("obdium", "install.json", log_path, db_path, job_id)
    except Exception as exc:
        _log(log_path, f"Pinokio indisponible ({exc}); installation MSI per-user")
        _install_obdium_msi(storage, log_path)
    exe = _obdium_exe()
    if not exe:
        raise RuntimeError("obdium introuvable apres installation")
    return exe


def _install_obdium_msi(storage, log_path):
    archive = Path(storage) / "downloads" / "obdium.msi"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {OBDIUM_MSI_URL}")
        urllib.request.urlretrieve(OBDIUM_MSI_URL, archive)
    _log(log_path, "Installation obdium (MSI per-user)")
    _run_cmd(
        ["msiexec", "/i", str(archive), "/qn", "ALLUSERS=2", "MSIINSTALLPERUSER=1"],
        log_path,
    )
    archive.unlink(missing_ok=True)
    _log(log_path, "obdium installe")


def _ensure_opencadstudio(log_path, db_path, job_id, storage):
    exe = _opencadstudio_exe()
    if exe:
        return exe
    _log(log_path, "OpenCADStudio absent: installation MSI per-user")
    _install_opencadstudio_msi(storage, log_path)
    exe = _opencadstudio_exe()
    if not exe:
        raise RuntimeError("OpenCADStudio introuvable apres installation")
    return exe


def _install_opencadstudio_msi(storage, log_path):
    programs = Path(os.environ["LOCALAPPDATA"]) / "Programs"
    archive = Path(storage) / "downloads" / "opencadstudio.msi"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {OPENCADSTUDIO_MSI_URL}")
        urllib.request.urlretrieve(OPENCADSTUDIO_MSI_URL, archive)
    tmp = programs / "_hub_tmp_ocs"
    if tmp.exists():
        shutil.rmtree(tmp)
    _log(log_path, f"Extraction administrative OpenCADStudio dans {tmp}")
    _run_cmd(["msiexec", "/a", str(archive), "/qn", f"TARGETDIR={tmp}"], log_path)
    src = next(iter([p for p in tmp.iterdir() if p.is_dir()]), None)
    target = programs / "OpenCADStudio"
    if not src:
        raise RuntimeError("Extraction MSI vide")
    if target.exists():
        shutil.rmtree(target)
    src.rename(target)
    shutil.rmtree(tmp, ignore_errors=True)
    archive.unlink(missing_ok=True)
    _log(log_path, f"OpenCADStudio installe: {target}")


def _ensure_forgent(log_path, db_path, job_id, storage):
    exe = _forgent_exe()
    if exe:
        return exe
    _log(log_path, "Forgent3D absent: installation")
    try:
        _run_pterm("forgent3d", "install.json", log_path, db_path, job_id)
    except Exception as exc:
        _log(log_path, f"Pinokio indisponible ({exc}); installation NSIS per-user")
        _install_forgent_nsis(storage, log_path)
    exe = _forgent_exe()
    if not exe:
        raise RuntimeError("Forgent3D introuvable apres installation")
    return exe


def _install_forgent_nsis(storage, log_path):
    archive = Path(storage) / "downloads" / "forgent3d-setup.exe"
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, f"Telechargement {FORGENT3D_SETUP_URL}")
        urllib.request.urlretrieve(FORGENT3D_SETUP_URL, archive)
    _log(log_path, "Installation Forgent3D (NSIS silencieux, per-user)")
    _run_cmd([str(archive), "/S"], log_path)
    archive.unlink(missing_ok=True)
    _log(log_path, "Forgent3D installe")


def _ensure_openscad(log_path, db_path, job_id, storage):
    exe = _openscad_exe()
    if exe:
        return exe
    _log(log_path, "OpenSCAD absent: installation")
    try:
        _run_pterm("openscad", "install.json", log_path, db_path, job_id)
    except Exception as exc:
        _log(log_path, f"Pinokio indisponible ({exc}); installation portable")
        _install_openscad_zip(storage, log_path)
    exe = _openscad_exe()
    if not exe:
        raise RuntimeError("OpenSCAD introuvable apres installation")
    return exe


def _install_openscad_zip(storage, log_path):
    programs = Path(os.environ["LOCALAPPDATA"]) / "Programs"
    archive = Path(storage) / "downloads" / "openscad-snapshot.zip"
    archive.parent.mkdir(parents=True, exist_ok=True)
    _log(log_path, f"Telechargement {OPENS_CAD_SNAPSHOT}")
    urllib.request.urlretrieve(OPENS_CAD_SNAPSHOT, archive)
    _log(log_path, "Extraction de l'archive")
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(programs)
    src = programs / OPENS_CAD_SNAPSHOT_DIR
    target = programs / "OpenSCAD"
    if target.exists():
        shutil.rmtree(target)
    src.rename(target)
    archive.unlink(missing_ok=True)
    _log(log_path, f"OpenSCAD portable installe: {target}")


def _is_lfs_pointer(path):
    try:
        with open(path, "rb") as handle:
            return b"git-lfs.github.com/spec" in handle.read(100)
    except OSError:
        return False


def _find_entry(dest, entry):
    if entry:
        picked = dest / entry
        if picked.exists():
            if _is_lfs_pointer(picked):
                raise RuntimeError("Modele Git LFS non telecharge (depot LFS non supporte)")
            return picked
    scad = [p for p in sorted(dest.rglob("*.scad")) if not _is_lfs_pointer(p)]
    if not scad:
        raise RuntimeError("Aucun fichier .scad dans le depot")
    top = [p for p in scad if p.parent == dest]
    return (top or scad)[0]


def _find_model(dest):
    files = [p for p in dest.rglob("*") if p.is_file() and ".git" not in p.parts]
    lfs_only = 0
    for app_name, exts in MODEL_ROUTES:
        hits = [p for p in files if p.suffix.lower() in exts]
        if not hits:
            continue
        hits.sort(key=lambda p: (p.parent != dest, str(p)))
        for picked in hits[:25]:
            if not _is_lfs_pointer(picked):
                return app_name, picked
        if len(hits) <= 25:
            lfs_only += len(hits)
            continue
        raise RuntimeError("Depot Git LFS: contenu non telecharge automatiquement")
    if lfs_only:
        raise RuntimeError("Depot Git LFS: contenu non telecharge automatiquement")
    raise RuntimeError("Aucun fichier modele (.scad, .FCStd, .dxf, STEP, STL...) dans le depot")


def _clone_repo(repo, storage, log_path, db_path=None, job_id=None):
    url = (repo.get("html_url") or "").rstrip("/")
    if not url.startswith("https://github.com/"):
        raise RuntimeError("URL de clone non autorisee")
    dest = Path(storage) / "hub" / f'{repo["id"]}_{repo["name"]}'
    if not (dest / ".git").exists():
        max_kb = int(os.environ.get("PROJET_CAO_MAX_CLONE_KB", "250000"))
        if (repo.get("size_kb") or 0) > max_kb:
            raise RuntimeError("Depot trop volumineux (clone automatique refuse)")
        dest.parent.mkdir(parents=True, exist_ok=True)
        _log(log_path, "Clone sans contenu Git LFS")
        env = dict(os.environ, GIT_LFS_SKIP_SMUDGE="1")

        def _started(pid):
            if db_path and job_id:
                _set_status(db_path, job_id, "installing", pid=pid)

        _run_cmd(
            [shutil.which("git") or "git", "clone", "--depth", "1", url + ".git", str(dest)],
            log_path, env=env, on_start=_started,
        )
    return dest


def _control_up():
    try:
        with urllib.request.urlopen(CONTROL_URL, timeout=2) as response:
            return response.status == 200
    except Exception:
        return False


def _ensure_pinokio(log_path):
    if _control_up():
        return
    exe = next((p for p in PINOKIO_EXE_CANDIDATES if p.exists()), None)
    if not exe:
        raise RuntimeError("Pinokio.exe introuvable")
    _log(log_path, f"Demarrage de Pinokio: {exe}")
    subprocess.Popen(
        [str(exe)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    for _ in range(30):
        time.sleep(1)
        if _control_up():
            return
    raise RuntimeError("Pinokio ne repond pas")


def _ensure_pterm(log_path):
    if PTERM.exists():
        return PTERM
    _log(log_path, "Installation locale de pterm")
    _run_cmd(
        [shutil.which("npm") or "npm.cmd", "install", "--no-audit", "--no-fund"],
        log_path,
        cwd=HUB_DIR,
    )
    if not PTERM.exists():
        raise RuntimeError("pterm introuvable apres npm install")
    return PTERM


def _ensure_launcher(app):
    src = HUB_DIR / "launchers" / app
    dst = PINOKIO_HOME / "api" / app
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        shutil.copy2(item, dst / item.name)
    return dst


def _run_pterm(app, script, log_path, db_path, job_id, status="installing"):
    _ensure_pinokio(log_path)
    pterm = _ensure_pterm(log_path)
    _ensure_launcher(app)
    ref = f"pinokio://127.0.0.1:42000/api/{app}"
    _log(log_path, f"pterm start {script} --ref {ref}")
    proc = subprocess.Popen(
        ["cmd", "/c", str(pterm), "start", script, "--ref", ref],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        cwd=str(HUB_DIR),
    )
    _set_status(db_path, job_id, status, pid=proc.pid)
    for line in proc.stdout:
        _log(log_path, line.rstrip())
    if proc.wait() != 0:
        raise RuntimeError(f"pterm {script} a echoue (code {proc.returncode})")


def _run_cmd(args, log_path, cwd=None, env=None, on_start=None):
    _log(log_path, "> " + " ".join(str(a) for a in args))
    proc = subprocess.Popen(
        [str(a) for a in args],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        cwd=str(cwd) if cwd else None,
        env=env,
    )
    if on_start:
        on_start(proc.pid)
    for line in proc.stdout:
        _log(log_path, line.rstrip())
    if proc.wait() != 0:
        raise RuntimeError(f"Commande echouee: {args[0]} (code {proc.returncode})")
