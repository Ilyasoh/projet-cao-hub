"""
Projet CAO - Plateforme PC type CATIA (v2, phases 0 a 14 traitees ou documentees)
Backend local: FastAPI + SQLite (master.db, mode WAL)
Lancer (WSL/Linux):  python3 -m uvicorn app:app --host 127.0.0.1 --port 8765
Lancer (Windows):    double-clic Demarrer_Projet_CAO.bat
Puis ouvrir:         http://127.0.0.1:8765
Variables: PROJET_CAO_DB / PROJET_CAO_STORAGE (tests), CAD_PYTHON (worker CAD),
           CCX_PATH (CalculiX si installe), PROJET_CAO_MAX_UPLOAD_MB (defaut 200)
Version schema: 2 (migrations douces + table schema_meta)
"""
import hashlib
import io
import json
import logging
import logging.handlers
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import advanced_plm
import agent
import freecad_bridge
import hub_launcher

if getattr(sys, "frozen", False):
    BASE = Path(sys.executable).resolve().parent
    _cands = [BASE, BASE.parent, BASE.parent.parent, BASE.parent.parent.parent]
    _DEFAULT_DB = next((p / "master.db" for p in _cands if (p / "master.db").exists()), BASE / "master.db")
else:
    BASE = Path(__file__).resolve().parent
    _DEFAULT_DB = BASE.parent / "master.db"

DB_PATH = Path(os.environ.get("PROJET_CAO_DB", _DEFAULT_DB))
ROOT = DB_PATH.parent
STORAGE = Path(os.environ.get("PROJET_CAO_STORAGE", ROOT / "storage"))
STATIC = BASE / "static"
if not STATIC.exists() and hasattr(sys, "_MEIPASS"):
    STATIC = Path(sys._MEIPASS) / "static"

SCHEMA_VERSION = 2
MAX_UPLOAD_BYTES = int(os.environ.get("PROJET_CAO_MAX_UPLOAD_MB", "200")) * 1024 * 1024
ALLOWED_EXTENSIONS = {
    ".step", ".stp", ".stl", ".dxf", ".fcstd", ".pdf", ".svg", ".csv",
    ".dbc", ".kicad_pcb", ".kicad_sch", ".txt", ".zip", ".glb", ".gltf",
}
EXT_TO_KIND = {
    ".step": "STEP", ".stp": "STEP", ".stl": "STL", ".dxf": "DXF",
    ".fcstd": "FCSTD", ".pdf": "PDF", ".svg": "SVG", ".dbc": "DBC",
    ".kicad_pcb": "KICAD_PCB", ".kicad_sch": "KICAD_SCH", ".glb": "GLB",
}

app = FastAPI(title="Projet CAO - Plateforme PC", version="0.2.0")

LOG_DIR = BASE / "logs"
try:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _handlers = [logging.handlers.RotatingFileHandler(
        LOG_DIR / "server.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")]
except OSError:
    _handlers = [logging.StreamHandler()]
logging.basicConfig(handlers=_handlers, level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("projet_cao")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_db():
    if not DB_PATH.exists():
        raise HTTPException(500, f"Base introuvable: {DB_PATH}")
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")
    return con


def _add_column(con, table, column, decl):
    cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})").fetchall()]
    if cols and column not in cols:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def log_audit(con, action, entity, entity_id, details=None):
    try:
        con.execute(
            "INSERT INTO audit_log(action, entity, entity_id, details_json, created_at) VALUES(?,?,?,?,?)",
            (action, entity, entity_id, json.dumps(details or {}), now_iso()),
        )
    except sqlite3.Error:
        pass


def ensure_platform_tables(con):
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS projects (
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
          description TEXT DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS parts (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          name TEXT NOT NULL, parameters_json TEXT DEFAULT '{}',
          revision_no INTEGER DEFAULT 1, status TEXT DEFAULT 'brouillon',
          created_at TEXT NOT NULL, updated_at TEXT,
          UNIQUE(project_id, name));
        CREATE TABLE IF NOT EXISTS documents (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          part_id INTEGER REFERENCES parts(id) ON DELETE SET NULL,
          filename TEXT NOT NULL, kind TEXT DEFAULT 'AUTRE', sha256 TEXT NOT NULL,
          size_bytes INTEGER NOT NULL DEFAULT 0, storage_path TEXT NOT NULL,
          created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS revisions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
          revision_no INTEGER NOT NULL, status TEXT DEFAULT 'brouillon',
          document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL,
          notes TEXT DEFAULT '', geometry_json TEXT DEFAULT '{}', created_at TEXT NOT NULL,
          UNIQUE(part_id, revision_no));
        CREATE TABLE IF NOT EXISTS bom_items (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          parent_part_id INTEGER REFERENCES parts(id) ON DELETE SET NULL,
          child_name TEXT NOT NULL, quantity REAL DEFAULT 1, unit TEXT DEFAULT 'piece',
          notes TEXT DEFAULT '', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS assemblies (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          name TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(project_id, name));
        CREATE TABLE IF NOT EXISTS assembly_items (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          assembly_id INTEGER NOT NULL REFERENCES assemblies(id) ON DELETE CASCADE,
          part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
          pos_x REAL DEFAULT 0, pos_y REAL DEFAULT 0, pos_z REAL DEFAULT 0,
          rot_x REAL DEFAULT 0, rot_y REAL DEFAULT 0, rot_z REAL DEFAULT 0,
          quantity INTEGER DEFAULT 1, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS audit_log (
          id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL, entity TEXT,
          entity_id INTEGER, details_json TEXT DEFAULT '{}', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS ai_proposals (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          prompt TEXT NOT NULL, template TEXT NOT NULL, params_json TEXT DEFAULT '{}',
          script_text TEXT DEFAULT '', status TEXT DEFAULT 'propose', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS requirements (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          reference TEXT NOT NULL, text TEXT NOT NULL,
          part_id INTEGER REFERENCES parts(id) ON DELETE SET NULL,
          test_status TEXT DEFAULT 'non_teste', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS can_messages (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          can_id INTEGER, name TEXT NOT NULL, dlc INTEGER DEFAULT 0, sender TEXT DEFAULT '',
          UNIQUE(project_id, can_id, name));
        CREATE TABLE IF NOT EXISTS can_signals (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          message_id INTEGER NOT NULL REFERENCES can_messages(id) ON DELETE CASCADE,
          name TEXT NOT NULL, start_bit INTEGER DEFAULT 0, length INTEGER DEFAULT 0,
          factor REAL DEFAULT 1, offset REAL DEFAULT 0, unit TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS simulation_jobs (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL,
          solver TEXT DEFAULT 'calculix', status TEXT DEFAULT 'cree',
          result_json TEXT DEFAULT '{}', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS launch_jobs (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          repo_id INTEGER NOT NULL REFERENCES repos(id),
          action TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'queued',
          pid INTEGER,
          log_path TEXT,
          message TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_parts_project ON parts(project_id);
        CREATE INDEX IF NOT EXISTS idx_docs_project ON documents(project_id);
        CREATE INDEX IF NOT EXISTS idx_docs_part ON documents(part_id);
        CREATE INDEX IF NOT EXISTS idx_rev_part ON revisions(part_id);
        CREATE INDEX IF NOT EXISTS idx_bom_project ON bom_items(project_id);
        CREATE INDEX IF NOT EXISTS idx_asm_items ON assembly_items(assembly_id);
        CREATE INDEX IF NOT EXISTS idx_req_project ON requirements(project_id);
        """
    )
    advanced_plm.ensure_extension(con)
    _add_column(con, "parts", "revision_no", "INTEGER DEFAULT 1")
    _add_column(con, "parts", "status", "TEXT DEFAULT 'brouillon'")
    _add_column(con, "parts", "updated_at", "TEXT")
    _add_column(con, "revisions", "geometry_json", "TEXT DEFAULT '{}'")
    _add_column(con, "repos", "runnable_kind", "TEXT")
    con.execute(
        "INSERT INTO schema_meta(key,value) VALUES('schema_version',?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(SCHEMA_VERSION),),
    )
    if con.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0:
        ts = now_iso()
        con.execute(
            "INSERT INTO projects(name,description,created_at,updated_at) VALUES(?,?,?,?)",
            ("Plateforme CAO type CATIA", "Premier projet cree automatiquement par le socle PC", ts, ts),
        )
    try:
        con.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS repos_fts USING fts5(full_name, description, content='repos', content_rowid='id')"
        )
        fts_n = con.execute("SELECT COUNT(*) FROM repos_fts").fetchone()[0]
        repos_n = con.execute("SELECT COUNT(*) FROM repos").fetchone()[0]
        if fts_n != repos_n:
            con.execute("DELETE FROM repos_fts")
            con.execute("INSERT INTO repos_fts(rowid, full_name, description) SELECT id, full_name, COALESCE(description,'') FROM repos")
    except sqlite3.Error as e:
        logger.warning("FTS indisponible: %s", e)


@app.on_event("startup")
def startup():
    logger.info("Demarrage Projet CAO - db=%s schema=%s", DB_PATH, SCHEMA_VERSION)
    con = get_db()
    try:
        ensure_platform_tables(con)
        con.commit()
    finally:
        con.close()
    stale = hub_launcher.fail_stale_jobs(DB_PATH)
    if stale:
        logger.warning("Jobs orphelins marques failed: %s", stale)


def row_to_dict(r):
    return dict(r) if r is not None else None


def get_project_or_404(con, project_id):
    p = con.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if not p:
        raise HTTPException(404, "Projet introuvable")
    return p


def bom_csv_text(con, project_id):
    rows = con.execute(
        "SELECT child_name, quantity, unit, notes FROM bom_items WHERE project_id=? ORDER BY id",
        (project_id,),
    ).fetchall()
    lines = ["designation,quantite,unite,notes"]
    for r in rows:
        cells = [str(r["child_name"]), str(r["quantity"]), str(r["unit"]), str(r["notes"] or "")]
        lines.append(",".join('"' + c.replace('"', '""') + '"' for c in cells))
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ Socle API
@app.get("/api/health")
def health():
    con = get_db()
    try:
        repos = con.execute("SELECT COUNT(*) FROM repos").fetchone()[0]
        return {"status": "ok", "db": str(DB_PATH), "repos": repos,
                "schema_version": SCHEMA_VERSION, "time": now_iso()}
    finally:
        con.close()


@app.get("/api/stats")
def stats():
    con = get_db()
    try:
        ensure_platform_tables(con)

        def count(t):
            return con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]

        stats = {
            "repos": count("repos"), "categories": count("categories"),
            "total_stars": con.execute("SELECT COALESCE(SUM(stars),0) FROM repos").fetchone()[0],
            "projects": count("projects"), "parts": count("parts"),
            "documents": count("documents"), "revisions": count("revisions"),
            "bom_items": count("bom_items"), "assemblies": count("assemblies"),
            "requirements": count("requirements"), "ai_proposals": count("ai_proposals"),
            "schema_version": SCHEMA_VERSION,
        }
        stats.update(advanced_plm.stats_extra(con))
        return stats
    finally:
        con.close()


@app.get("/api/categories")
def categories():
    con = get_db()
    try:
        rows = con.execute(
            "SELECT code, name, repo_count, total_stars FROM v_category_counts ORDER BY code"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


RUNNABLE_KIND = Literal["gui", "web", "cli", "mcp", "lib", "plugin", "data", "resource"]


@app.get("/api/repos")
def repos(category: str | None = Query(default=None), search: str | None = Query(default=None),
          kind: RUNNABLE_KIND | None = Query(default=None),
          limit: int = Query(default=200, ge=1, le=500), offset: int = Query(default=0, ge=0)):
    con = get_db()
    try:
        sql = ("SELECT id, full_name, html_url, description, language, stars, forks,"
               " license_spdx, pushed_at, category_code, runnable_kind FROM repos WHERE 1=1")
        args = []
        if category:
            sql += " AND category_code = ?"; args.append(category)
        if kind:
            sql += " AND runnable_kind = ?"; args.append(kind)
        if search:
            sql += " AND (full_name LIKE ? OR description LIKE ?)"; args += [f"%{search}%", f"%{search}%"]
        sql += " ORDER BY category_code, stars DESC LIMIT ? OFFSET ?"; args += [limit, offset]
        rows = [dict(r) for r in con.execute(sql, args).fetchall()]
        for r in rows:
            r["launchable"] = hub_launcher.is_launchable(r)
            if r["launchable"]:
                r["integration"] = None
                r["block_reason"] = None
            else:
                r["integration"] = hub_launcher.integration_info(r)
                r["block_reason"] = hub_launcher.launch_blocked_reason(r)
        return rows
    finally:
        con.close()


@app.post("/api/repos/{repo_id}/launch", status_code=202)
def launch_repo(repo_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        row = con.execute("SELECT * FROM repos WHERE id=?", (repo_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Repo inconnu")
        repo = dict(row)
    finally:
        con.close()
    if not hub_launcher.is_launchable(repo):
        raise HTTPException(409, hub_launcher.launch_blocked_reason(repo))
    job_id = hub_launcher.start_job(DB_PATH, repo, STORAGE)
    return {"job_id": job_id}


@app.post("/api/repos/{repo_id}/integrate")
def integrate_repo(repo_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        row = con.execute("SELECT * FROM repos WHERE id=?", (repo_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Repo inconnu")
        repo = dict(row)
    finally:
        con.close()
    if hub_launcher.is_launchable(repo):
        raise HTTPException(409, "Deja lancable en 1 clic")
    info = hub_launcher.integration_info(repo)
    if info["mode"] == "doc":
        return {
            "mode": "doc",
            "label": info["label"],
            "unlock": info["unlock"],
            "reason": hub_launcher.launch_blocked_reason(repo),
        }
    job_id = hub_launcher.start_integration_job(DB_PATH, repo, STORAGE)
    return {"job_id": job_id, "mode": info["mode"]}


@app.get("/api/launch/jobs/{job_id}")
def launch_job_status(job_id: int):
    job = hub_launcher.get_job(DB_PATH, job_id)
    if not job:
        raise HTTPException(404, "Job inconnu")
    job["log_tail"] = hub_launcher.tail_log(job.get("log_path"))
    con = get_db()
    try:
        row = con.execute(
            "SELECT full_name FROM repos WHERE id=?", (job["repo_id"],)
        ).fetchone()
    finally:
        con.close()
    recipe = hub_launcher.RECIPES.get(row["full_name"]) if row else None
    if recipe and recipe.get("kind") == "web" and hub_launcher.web_dist(STORAGE, recipe["app"]):
        spec = hub_launcher.WEB_APPS.get(recipe["app"], {})
        if spec.get("mount"):
            job["web_url"] = spec["mount"] + "/"
        else:
            job["web_url"] = f"/webapp/{job['repo_id']}/index.html"
    return job


@app.get("/webapp/{repo_id}")
def webapp_root(repo_id: int):
    return webapp_file(repo_id, "index.html")


@app.get("/webapp/{repo_id}/{subpath:path}")
def webapp_file(repo_id: int, subpath: str):
    con = get_db()
    try:
        row = con.execute(
            "SELECT full_name FROM repos WHERE id=?", (repo_id,)
        ).fetchone()
    finally:
        con.close()
    recipe = hub_launcher.RECIPES.get(row["full_name"]) if row else None
    if not recipe or recipe.get("kind") != "web":
        raise HTTPException(404, "Application web inconnue")
    dist = hub_launcher.web_dist(STORAGE, recipe["app"])
    if not dist:
        raise HTTPException(409, "Build web absent: lancer le repo d'abord")
    target = (dist / subpath).resolve()
    if not target.is_relative_to(dist.resolve()):
        raise HTTPException(404, "Chemin invalide")
    if target.is_dir():
        target = target / "index.html"
    if not target.exists():
        raise HTTPException(404, "Fichier introuvable")
    return FileResponse(target)


def _make_mount_handler(app_name, entry):
    def handler(subpath: str = ""):
        dist = hub_launcher.web_dist(STORAGE, app_name)
        if not dist:
            raise HTTPException(409, "Build web absent: lancer le repo d'abord")
        root = dist.resolve()
        target = (dist / (subpath or entry)).resolve()
        if not target.is_relative_to(root):
            raise HTTPException(404, "Chemin invalide")
        if target.is_dir():
            target = target / entry
        if not target.exists() and "." not in Path(subpath).name:
            target = root / entry
        if not target.exists():
            raise HTTPException(404, "Fichier introuvable")
        return FileResponse(target)
    return handler


for _app, _spec in hub_launcher.WEB_APPS.items():
    _mount = _spec.get("mount")
    if not _mount:
        continue
    _handler = _make_mount_handler(_app, _spec.get("entry", "index.html"))
    app.add_api_route(_mount, _handler, methods=["GET"])
    app.add_api_route(_mount + "/{subpath:path}", _handler, methods=["GET"])


@app.get("/videos.json")
def videos_json():
    for app in hub_launcher.WEB_APPS:
        dist = hub_launcher.web_dist(STORAGE, app)
        if dist and (dist / "videos.json").exists():
            return FileResponse(dist / "videos.json")
    raise HTTPException(404, "Fichier introuvable")


@app.post("/api/launch/jobs/{job_id}/stop")
def launch_job_stop(job_id: int):
    try:
        hub_launcher.stop_job(DB_PATH, job_id)
    except KeyError:
        raise HTTPException(404, "Job inconnu")
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"status": "stopped"}


@app.get("/api/hub/cache")
def hub_cache_info():
    return hub_launcher.cache_info(STORAGE)


@app.post("/api/hub/cache/clear")
def hub_cache_clear():
    con = get_db()
    try:
        ensure_platform_tables(con)
    finally:
        con.close()
    try:
        return hub_launcher.clear_cache(STORAGE, DB_PATH)
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@app.get("/api/search")
def search(q: str = Query(min_length=1), limit: int = Query(default=50, ge=1, le=200)):
    con = get_db()
    try:
        ensure_platform_tables(con)
        terms = [t for t in re.findall(r"[A-Za-z0-9_.-]+", q) if t]
        found = []
        if terms:
            try:
                match = " OR ".join(f'"{t}"*' for t in terms)
                found = [dict(r) for r in con.execute(
                    """SELECT r.id, r.full_name, r.stars, r.category_code, r.html_url
                       FROM repos_fts f JOIN repos r ON r.id=f.rowid
                       WHERE repos_fts MATCH ? ORDER BY r.stars DESC LIMIT ?""",
                    (match, limit),
                ).fetchall()]
            except sqlite3.Error:
                found = []
        if not found:
            found = [dict(r) for r in con.execute(
                """SELECT id, full_name, stars, category_code, html_url FROM repos
                   WHERE full_name LIKE ? OR description LIKE ? ORDER BY stars DESC LIMIT ?""",
                (f"%{q}%", f"%{q}%", limit),
            ).fetchall()]
        parts = [dict(r) for r in con.execute(
            "SELECT id, name, project_id, status FROM parts WHERE name LIKE ? LIMIT ?",
            (f"%{q}%", limit),
        ).fetchall()]
        return {"repos": found, "parts": parts}
    finally:
        con.close()


# ------------------------------------------------------------------ Projets
class ProjectCreate(BaseModel):
    name: str
    description: str = ""


@app.get("/api/projects")
def list_projects():
    con = get_db()
    try:
        ensure_platform_tables(con)
        rows = con.execute(
            """SELECT p.*, COUNT(DISTINCT pa.id) AS parts_count, COUNT(DISTINCT d.id) AS documents_count
               FROM projects p LEFT JOIN parts pa ON pa.project_id=p.id
               LEFT JOIN documents d ON d.project_id=p.id GROUP BY p.id ORDER BY p.id"""
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


@app.post("/api/projects")
def create_project(body: ProjectCreate):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Nom de projet vide")
    con = get_db()
    try:
        ensure_platform_tables(con)
        ts = now_iso()
        try:
            cur = con.execute("INSERT INTO projects(name,description,created_at,updated_at) VALUES(?,?,?,?)",
                              (name, body.description, ts, ts))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Un projet avec ce nom existe deja")
        log_audit(con, "project.create", "project", cur.lastrowid, {"name": name})
        con.commit()
        return row_to_dict(con.execute("SELECT * FROM projects WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()


# ------------------------------------------------------------------ Pieces / revisions
class PartCreate(BaseModel):
    name: str
    parameters: dict = {}


@app.get("/api/projects/{project_id}/parts")
def list_parts(project_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        return [dict(r) for r in con.execute(
            "SELECT * FROM parts WHERE project_id=? ORDER BY id", (project_id,)).fetchall()]
    finally:
        con.close()


@app.post("/api/projects/{project_id}/parts")
def create_part(project_id: int, body: PartCreate):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "Nom de piece vide")
        ts = now_iso()
        try:
            cur = con.execute(
                "INSERT INTO parts(project_id,name,parameters_json,revision_no,status,created_at,updated_at) VALUES(?,?,?,1,'brouillon',?,?)",
                (project_id, name, json.dumps(body.parameters), ts, ts))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Une piece avec ce nom existe deja dans ce projet")
        con.execute(
            "INSERT INTO revisions(part_id,revision_no,status,notes,created_at) VALUES(?,1,'brouillon','Creation',?)",
            (cur.lastrowid, ts))
        log_audit(con, "part.create", "part", cur.lastrowid, {"name": name, "project_id": project_id})
        con.commit()
        return row_to_dict(con.execute("SELECT * FROM parts WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()


class RevisionCreate(BaseModel):
    document_id: int | None = None
    status: str = "brouillon"
    notes: str = ""


@app.get("/api/parts/{part_id}/revisions")
def list_revisions(part_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        return [dict(r) for r in con.execute(
            "SELECT * FROM revisions WHERE part_id=? ORDER BY revision_no", (part_id,)).fetchall()]
    finally:
        con.close()


@app.post("/api/parts/{part_id}/revisions")
def create_revision(part_id: int, body: RevisionCreate):
    if body.status not in ("brouillon", "valide", "publie"):
        raise HTTPException(422, "Statut invalide (brouillon|valide|publie)")
    con = get_db()
    try:
        ensure_platform_tables(con)
        part = con.execute("SELECT * FROM parts WHERE id=?", (part_id,)).fetchone()
        if not part:
            raise HTTPException(404, "Piece introuvable")
        if body.document_id is not None:
            if not con.execute("SELECT 1 FROM documents WHERE id=? AND project_id=?",
                               (body.document_id, part["project_id"])).fetchone():
                raise HTTPException(404, "Document introuvable dans ce projet")
        nxt = con.execute("SELECT COALESCE(MAX(revision_no),0)+1 FROM revisions WHERE part_id=?",
                          (part_id,)).fetchone()[0]
        ts = now_iso()
        cur = con.execute(
            "INSERT INTO revisions(part_id,revision_no,status,document_id,notes,created_at) VALUES(?,?,?,?,?,?)",
            (part_id, nxt, body.status, body.document_id, body.notes, ts))
        con.execute("UPDATE parts SET revision_no=?, status=?, updated_at=? WHERE id=?",
                    (nxt, body.status, ts, part_id))
        log_audit(con, "part.revision", "part", part_id, {"revision_no": nxt, "status": body.status})
        con.commit()
        return row_to_dict(con.execute("SELECT * FROM revisions WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()


@app.get("/api/audit")
def audit(limit: int = Query(default=100, ge=1, le=500)):
    con = get_db()
    try:
        ensure_platform_tables(con)
        return [dict(r) for r in con.execute(
            "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
    finally:
        con.close()


# ------------------------------------------------------------------ Documents
@app.get("/api/projects/{project_id}/documents")
def list_documents(project_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        return [dict(r) for r in con.execute(
            "SELECT * FROM documents WHERE project_id=? ORDER BY id DESC", (project_id,)).fetchall()]
    finally:
        con.close()


@app.post("/api/projects/{project_id}/upload")
async def upload_document(project_id: int, file: UploadFile = File(...),
                          kind: str = Form("AUTRE"), part_id: int | None = Form(None)):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        if part_id is not None:
            if not con.execute("SELECT 1 FROM parts WHERE id=? AND project_id=?",
                               (part_id, project_id)).fetchone():
                raise HTTPException(404, "Piece introuvable dans ce projet")
    finally:
        con.close()
    safe_name = Path(file.filename or "fichier").name
    ext = Path(safe_name).suffix.lower()
    if not safe_name or ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(422, f"Extension non autorisee: {ext or safe_name}")
    dest_dir = (STORAGE / "projects" / str(project_id)).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / safe_name
    if not dest.resolve().is_relative_to(STORAGE.resolve()):
        raise HTTPException(422, "Chemin refuse")
    h = hashlib.sha256()
    size = 0
    too_big = False
    with open(dest, "wb") as out:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                too_big = True
                break
            out.write(chunk)
            h.update(chunk)
    if too_big:
        dest.unlink(missing_ok=True)
        raise HTTPException(413, "Fichier trop volumineux")
    final_kind = EXT_TO_KIND.get(ext, kind.upper()) if kind.upper() == "AUTRE" else kind.upper()
    rel = str(dest.relative_to(ROOT)) if dest.is_relative_to(ROOT) else str(dest)
    con = get_db()
    try:
        cur = con.execute(
            "INSERT INTO documents(project_id,part_id,filename,kind,sha256,size_bytes,storage_path,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (project_id, part_id, safe_name, final_kind, h.hexdigest(), size, rel, now_iso()))
        log_audit(con, "document.upload", "document", cur.lastrowid,
                  {"filename": safe_name, "kind": final_kind, "project_id": project_id})
        con.commit()
        return row_to_dict(con.execute("SELECT * FROM documents WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()


@app.get("/api/documents/{document_id}/file")
def document_file(document_id: int):
    con = get_db()
    try:
        doc = con.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
    finally:
        con.close()
    if not doc:
        raise HTTPException(404, "Document introuvable")
    path = (ROOT / doc["storage_path"]).resolve()
    if not path.is_relative_to(STORAGE.resolve()) or not path.exists():
        raise HTTPException(404, "Fichier absent du stockage")
    media = {".step": "model/step", ".stp": "model/step", ".stl": "model/stl",
             ".dxf": "image/vnd.dxf", ".pdf": "application/pdf", ".svg": "image/svg+xml"}.get(
             path.suffix.lower(), "application/octet-stream")
    return FileResponse(path, media_type=media, filename=doc["filename"])


# ------------------------------------------------------------------ BOM
class BomItemCreate(BaseModel):
    child_name: str
    quantity: float = 1
    unit: str = "piece"
    part_id: int | None = None
    notes: str = ""


@app.get("/api/projects/{project_id}/bom")
def list_bom(project_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        return [dict(r) for r in con.execute(
            "SELECT * FROM bom_items WHERE project_id=? ORDER BY id", (project_id,)).fetchall()]
    finally:
        con.close()


@app.post("/api/projects/{project_id}/bom/items")
def create_bom_item(project_id: int, body: BomItemCreate):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        cur = con.execute(
            "INSERT INTO bom_items(project_id,parent_part_id,child_name,quantity,unit,notes,created_at) VALUES(?,?,?,?,?,?,?)",
            (project_id, body.part_id, body.child_name.strip(), body.quantity, body.unit, body.notes, now_iso()))
        log_audit(con, "bom.item.create", "bom_item", cur.lastrowid, {"project_id": project_id})
        con.commit()
        return row_to_dict(con.execute("SELECT * FROM bom_items WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()


@app.get("/api/projects/{project_id}/bom.csv")
def bom_csv(project_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        text = bom_csv_text(con, project_id)
    finally:
        con.close()
    return Response(text, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="bom_projet_{project_id}.csv"'})


# ------------------------------------------------------------------ Generation CAD (worker isole)
def cad_python():
    env = os.environ.get("CAD_PYTHON")
    if env:
        return env
    candidates = [
        BASE / ".venv" / "Scripts" / "python.exe",
        BASE / ".venv" / "bin" / "python",
        Path.home() / ".venvs" / "projet-cao" / "bin" / "python",
        Path.home() / ".venvs" / "projet-cao" / "Scripts" / "python.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    if getattr(sys, "frozen", False):
        # En mode exe, sys.executable est l'exe lui-meme : on cherche un python externe
        # (installe sur la machine, build123d requis pour le worker CAD).
        import shutil

        for name in ("python.exe", "python"):
            found = shutil.which(name)
            if found:
                return found
    return sys.executable


def worker_script(name: str) -> Path:
    """Localise un worker tools/<name> : dev, exe one-dir (_MEIPASS), ou arbre parent."""
    cands = [BASE / "tools" / name, BASE.parent / "tools" / name,
             BASE.parent.parent / "tools" / name, BASE.parent.parent.parent / "tools" / name]
    if hasattr(sys, "_MEIPASS"):
        cands.insert(0, Path(sys._MEIPASS) / "tools" / name)
    for c in cands:
        if c.exists():
            return c
    return cands[0]


def run_cad_worker(spec: dict, project_id: int) -> dict:
    script = worker_script("cad_generate.py")
    if not script.exists():
        raise HTTPException(503, "Worker CAD absent: platform_pc/tools/cad_generate.py")
    req_dir = STORAGE / "projects" / str(project_id) / "requests"
    req_dir.mkdir(parents=True, exist_ok=True)
    req_path = req_dir / f"req_{uuid.uuid4().hex[:8]}.json"
    req_path.write_text(json.dumps(spec), encoding="utf-8")
    timeout = int(os.environ.get("CAD_TIMEOUT_SEC", "180"))
    try:
        proc = subprocess.run([cad_python(), str(script), "--request", str(req_path)],
                              capture_output=True, text=True, timeout=timeout, cwd=str(BASE))
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "Generation CAD depasse le delai (worker tue, serveur intact)")
    except OSError as e:
        raise HTTPException(503, f"Worker CAD impossible a lancer: {e}")
    marker = "RESULT_JSON="
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith(marker)), None)
    if proc.returncode != 0 or line is None:
        detail = (proc.stderr or proc.stdout)[-2000:]
        raise HTTPException(502, f"Echec du worker CAD: {detail}")
    return json.loads(line[len(marker):])


def register_generated(con, project_id, part_name, params, result, notes=""):
    ts = now_iso()
    part = con.execute("SELECT * FROM parts WHERE project_id=? AND name=?",
                       (project_id, part_name)).fetchone()
    if part:
        part_id = part["id"]
        con.execute("UPDATE parts SET parameters_json=?, updated_at=? WHERE id=?",
                    (json.dumps(params), ts, part_id))
    else:
        cur = con.execute(
            "INSERT INTO parts(project_id,name,parameters_json,revision_no,status,created_at,updated_at) VALUES(?,?,?,1,'brouillon',?,?)",
            (project_id, part_name, json.dumps(params), ts, ts))
        part_id = cur.lastrowid
    doc_ids = {}
    for f in result.get("files", []):
        p = Path(f["path"]).resolve()
        if not p.is_relative_to(STORAGE.resolve()) or not p.exists():
            continue
        rel = str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)
        cur = con.execute(
            "INSERT INTO documents(project_id,part_id,filename,kind,sha256,size_bytes,storage_path,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (project_id, part_id, p.name, f["kind"], f["sha256"], f["size_bytes"], rel, ts))
        doc_ids[f["kind"]] = cur.lastrowid
    geom = result.get("geometry", {})
    status = "valide" if geom.get("is_valid") else "brouillon"
    nxt = con.execute("SELECT COALESCE(MAX(revision_no),0)+1 FROM revisions WHERE part_id=?",
                      (part_id,)).fetchone()[0]
    con.execute(
        "INSERT INTO revisions(part_id,revision_no,status,document_id,notes,geometry_json,created_at) VALUES(?,?,?,?,?,?,?)",
        (part_id, nxt, status, doc_ids.get("STEP") or doc_ids.get("STL"), notes, json.dumps(geom), ts))
    con.execute("UPDATE parts SET revision_no=?, status=?, updated_at=? WHERE id=?",
                (nxt, status, ts, part_id))
    log_audit(con, "cad.generate", "part", part_id,
              {"geometry": geom, "documents": doc_ids, "notes": notes})
    return part_id, doc_ids


class CadTemplateRequest(BaseModel):
    template: str
    part_name: str
    params: dict = {}


def perform_cad_generation(project_id, template, part_name, params):
    if template not in ("plaque", "support", "arbre", "boitier"):
        raise HTTPException(422, "Template inconnu (plaque|support|arbre|boitier)")
    out_dir = STORAGE / "projects" / str(project_id) / "generated" / part_name
    result = run_cad_worker(
        {"template": template, "params": params, "output_dir": str(out_dir), "name": part_name},
        project_id)
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        part_id, doc_ids = register_generated(con, project_id, part_name, params, result,
                                              notes=f"template={template}")
        con.commit()
        part = row_to_dict(con.execute("SELECT * FROM parts WHERE id=?", (part_id,)).fetchone())
    finally:
        con.close()
    return {"part": part, "document_ids": doc_ids, "geometry": result.get("geometry", {}),
            "warnings": result.get("warnings", [])}


@app.post("/api/projects/{project_id}/cad/template")
def cad_template(project_id: int, body: CadTemplateRequest):
    return perform_cad_generation(project_id, body.template, body.part_name.strip(), body.params)


# ------------------------------------------------------------------ Assemblages
class AssemblyCreate(BaseModel):
    name: str


class AssemblyItemCreate(BaseModel):
    part_id: int
    pos: list = [0, 0, 0]
    rot: list = [0, 0, 0]
    quantity: int = 1


@app.post("/api/projects/{project_id}/assemblies")
def create_assembly(project_id: int, body: AssemblyCreate):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        try:
            cur = con.execute("INSERT INTO assemblies(project_id,name,created_at) VALUES(?,?,?)",
                              (project_id, body.name.strip(), now_iso()))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Assemblage deja existant")
        log_audit(con, "assembly.create", "assembly", cur.lastrowid, {"project_id": project_id})
        con.commit()
        return row_to_dict(con.execute("SELECT * FROM assemblies WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()


@app.get("/api/projects/{project_id}/assemblies")
def list_assemblies(project_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        return [dict(r) for r in con.execute(
            "SELECT * FROM assemblies WHERE project_id=? ORDER BY id", (project_id,)).fetchall()]
    finally:
        con.close()


@app.post("/api/assemblies/{assembly_id}/items")
def add_assembly_item(assembly_id: int, body: AssemblyItemCreate):
    con = get_db()
    try:
        ensure_platform_tables(con)
        asm = con.execute("SELECT * FROM assemblies WHERE id=?", (assembly_id,)).fetchone()
        if not asm:
            raise HTTPException(404, "Assemblage introuvable")
        if not con.execute("SELECT 1 FROM parts WHERE id=? AND project_id=?",
                           (body.part_id, asm["project_id"])).fetchone():
            raise HTTPException(404, "Piece introuvable dans ce projet")
        pos = (list(body.pos) + [0, 0, 0])[:3]
        rot = (list(body.rot) + [0, 0, 0])[:3]
        cur = con.execute(
            "INSERT INTO assembly_items(assembly_id,part_id,pos_x,pos_y,pos_z,rot_x,rot_y,rot_z,quantity,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (assembly_id, body.part_id, pos[0], pos[1], pos[2], rot[0], rot[1], rot[2],
             max(1, body.quantity), now_iso()))
        con.commit()
        return row_to_dict(con.execute("SELECT * FROM assembly_items WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()


@app.post("/api/assemblies/{assembly_id}/generate")
def generate_assembly(assembly_id: int, explode: float = 0.0):
    con = get_db()
    try:
        ensure_platform_tables(con)
        asm = con.execute("SELECT * FROM assemblies WHERE id=?", (assembly_id,)).fetchone()
        if not asm:
            raise HTTPException(404, "Assemblage introuvable")
        items = con.execute(
            "SELECT ai.*, p.name AS part_name FROM assembly_items ai JOIN parts p ON p.id=ai.part_id WHERE ai.assembly_id=? ORDER BY ai.id",
            (assembly_id,)).fetchall()
        if not items:
            raise HTTPException(422, "Assemblage vide")
        spec_items = []
        for it in items:
            doc = con.execute(
                "SELECT * FROM documents WHERE part_id=? AND kind IN ('STEP','STL') ORDER BY CASE kind WHEN 'STEP' THEN 0 ELSE 1 END, id DESC LIMIT 1",
                (it["part_id"],)).fetchone()
            if not doc:
                raise HTTPException(422, f"Piece {it['part_name']} sans document STEP/STL genere")
            p = (ROOT / doc["storage_path"]).resolve()
            spec_items.append({
                "name": it["part_name"], "file": str(p), "kind": doc["kind"],
                "pos": [it["pos_x"], it["pos_y"], it["pos_z"]],
                "rot": [it["rot_x"], it["rot_y"], it["rot_z"]],
                "quantity": it["quantity"],
            })
        project_id = asm["project_id"]
        for it in items:
            con.execute(
                "INSERT INTO bom_items(project_id,parent_part_id,child_name,quantity,unit,notes,created_at) VALUES(?,?,?,?,?,?,?)",
                (project_id, it["part_id"], it["part_name"], it["quantity"], "piece",
                 f"assemblage:{asm['name']}", now_iso()))
        log_audit(con, "assembly.bom", "assembly", assembly_id, {"project_id": project_id})
        con.commit()
    finally:
        con.close()
    out_dir = STORAGE / "projects" / str(project_id) / "generated" / f"assembly_{assembly_id}"
    result = run_cad_worker(
        {"mode": "assembly", "items": spec_items, "output_dir": str(out_dir),
         "name": f"assembly_{assembly_id}", "explode": explode},
        project_id)
    con = get_db()
    try:
        doc_ids = {}
        for f in result.get("files", []):
            p = Path(f["path"]).resolve()
            if p.is_relative_to(STORAGE.resolve()) and p.exists():
                rel = str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)
                cur = con.execute(
                    "INSERT INTO documents(project_id,filename,kind,sha256,size_bytes,storage_path,created_at) VALUES(?,?,?,?,?,?,?)",
                    (project_id, p.name, f["kind"], f["sha256"], f["size_bytes"], rel, now_iso()))
                doc_ids[f["kind"]] = cur.lastrowid
        log_audit(con, "assembly.generate", "assembly", assembly_id,
                  {"geometry": result.get("geometry", {}), "documents": doc_ids})
        con.commit()
    finally:
        con.close()
    return {"assembly_id": assembly_id, "document_ids": doc_ids,
            "geometry": result.get("geometry", {}), "warnings": result.get("warnings", [])}


# ------------------------------------------------------------------ Simulation (Phase 8)
def fem_binaries():
    """Localise ccx et gmsh : env, PATH, puis l'environnement conda local ~/.venvs/fem-env."""
    if os.environ.get("PROJET_CAO_NO_FEM"):
        return None, None
    home_env = Path.home() / ".venvs" / "fem-env" / "bin"
    win_env = Path.home() / ".venvs" / "fem-env" / "Scripts"

    def find(env_name, *names):
        env_val = os.environ.get(env_name)
        if env_val:
            return env_val
        found = shutil.which(names[0])
        if found:
            return found
        for base in (home_env, win_env):
            for n in names:
                cand = base / n
                if cand.exists():
                    return str(cand)
        return None

    return find("CCX_PATH", "ccx", "ccx.exe"), find("GMSH_PATH", "gmsh", "gmsh.exe")


def run_fem_worker(step_abs: Path, out_dir: Path, name: str, params: dict, ccx: str, gmsh: str):
    script = worker_script("fem_run.py")
    if not script.exists():
        raise HTTPException(503, "Worker FEM absent: platform_pc/tools/fem_run.py")
    out_dir.mkdir(parents=True, exist_ok=True)
    req = {"step_path": str(step_abs), "output_dir": str(out_dir), "name": name,
           "ccx_path": ccx, "gmsh_path": gmsh, "params": params}
    req_path = out_dir / f"{name}_request.json"
    req_path.write_text(json.dumps(req), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(script), "--request", str(req_path)],
        capture_output=True, text=True, timeout=960)
    for line in (proc.stdout or "").splitlines():
        if line.startswith("RESULT_JSON="):
            return json.loads(line[len("RESULT_JSON="):])
    raise HTTPException(502, f"Worker FEM sans resultat (code {proc.returncode}): {(proc.stderr or proc.stdout)[-400:]}")


@app.post("/api/projects/{project_id}/simulations")
def create_simulation(project_id: int, document_id: int,
                      force_N: float = 1000.0, youngs_mpa: float = 200000.0,
                      poisson: float = 0.3, mesh_size_mm: float | None = None):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        doc = con.execute("SELECT * FROM documents WHERE id=? AND project_id=?",
                          (document_id, project_id)).fetchone()
        if not doc:
            raise HTTPException(404, "Document introuvable dans ce projet")
        step_abs = ROOT / doc["storage_path"]
        if step_abs.suffix.lower() not in (".step", ".stp") or not step_abs.exists():
            raise HTTPException(422, "La FEM requiert un document STEP existant")
        ccx, gmsh = fem_binaries()
        if not ccx or not gmsh:
            missing = "CalculiX (ccx)" if not ccx else "gmsh"
            cur = con.execute(
                "INSERT INTO simulation_jobs(project_id,document_id,solver,status,result_json,created_at) VALUES(?,?,?,'bloque_dependance',?,?)",
                (project_id, document_id, "calculix",
                 json.dumps({"error": f"{missing} non installe sur cette machine"}), now_iso()))
            con.commit()
            job = row_to_dict(con.execute("SELECT * FROM simulation_jobs WHERE id=?", (cur.lastrowid,)).fetchone())
            return JSONResponse(job, status_code=202)
        cur = con.execute(
            "INSERT INTO simulation_jobs(project_id,document_id,solver,status,created_at) VALUES(?,?,?,'en_cours',?)",
            (project_id, document_id, "calculix", now_iso()))
        job_id = cur.lastrowid
        con.commit()
    finally:
        con.close()

    out_dir = STORAGE / "projects" / str(project_id) / "simulations" / f"job{job_id}"
    params = {"force_N": force_N, "youngs_mpa": youngs_mpa, "poisson": poisson,
              "mesh_size_mm": mesh_size_mm}
    doc_ids = {}
    try:
        result = run_fem_worker(step_abs, out_dir, f"job{job_id}", params, ccx, gmsh)
    except Exception as e:  # worker parti ou timeout : job en echec, serveur intact
        result = {"ok": False, "error": str(e)[:500]}
    con = get_db()
    try:
        if result.get("ok"):
            for f in result.get("files", []):
                kind_map = {"INP": "FEM_INP", "FRD": "FEM_FRD", "DAT": "FEM_DAT"}
                if f["kind"] not in kind_map:
                    continue
                fpath = Path(f["path"])
                rel = str(fpath.relative_to(ROOT)) if fpath.is_relative_to(ROOT) else str(fpath)
                cur = con.execute(
                    "INSERT INTO documents(project_id,part_id,filename,kind,sha256,size_bytes,storage_path,created_at)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    (project_id, doc["part_id"], f["filename"], kind_map[f["kind"]],
                     f["sha256"], f["size_bytes"], rel, now_iso()))
                doc_ids[f["kind"]] = cur.lastrowid
            status = "termine"
        else:
            status = "echec"
        con.execute("UPDATE simulation_jobs SET status=?, result_json=? WHERE id=?",
                    (status, json.dumps(result)[:20000], job_id))
        log_audit(con, "simulation.run", "simulation_job", job_id,
                  {"project_id": project_id, "document_id": document_id, "status": status})
        con.commit()
        job = row_to_dict(con.execute("SELECT * FROM simulation_jobs WHERE id=?", (job_id,)).fetchone())
    finally:
        con.close()
    return {"job": job, "result": result, "document_ids": doc_ids}


# ------------------------------------------------------------------ CFD / OpenFOAM (Phase 8.3)
def cfd_binaries():
    if os.environ.get("PROJET_CAO_NO_CFD"):
        return None
    home_env = Path.home() / ".venvs" / "cfd-env" / "bin"
    for cand in (shutil.which("icoFoam"), home_env / "icoFoam"):
        if cand and Path(cand).exists():
            return str(cand)
    return None


def run_cfd_worker(out_dir: Path, name: str, params: dict):
    script = worker_script("cfd_run.py")
    if not script.exists():
        raise HTTPException(503, "Worker CFD absent: platform_pc/tools/cfd_run.py")
    out_dir.mkdir(parents=True, exist_ok=True)
    req = {"output_dir": str(out_dir), "name": name, "params": params,
           "env_prefix": str(Path.home() / ".venvs" / "cfd-env")}
    req_path = out_dir / f"{name}_request.json"
    req_path.write_text(json.dumps(req), encoding="utf-8")
    try:
        proc = subprocess.run([sys.executable, str(script), "--request", str(req_path)],
                              capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "CFD depasse le delai (worker tue, serveur intact)")
    for line in (proc.stdout or "").splitlines():
        if line.startswith("RESULT_JSON="):
            return json.loads(line[len("RESULT_JSON="):])
    raise HTTPException(502, f"Worker CFD sans resultat (code {proc.returncode}): {(proc.stderr or proc.stdout)[-400:]}")


@app.post("/api/projects/{project_id}/cfd/run")
def create_cfd(project_id: int, name: str | None = None,
               size_mm: float = 100.0, cells_per_side: int = 20, end_time_s: float = 0.5,
               lid_speed_m_s: float = 1.0, nu_m2_s: float = 1e-4):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        if not cfd_binaries():
            cur = con.execute(
                "INSERT INTO simulation_jobs(project_id,document_id,solver,status,result_json,created_at) VALUES(?,?,?,'bloque_dependance',?,?)",
                (project_id, None, "openfoam",
                 json.dumps({"error": "OpenFOAM (icoFoam/blockMesh) non installe sur cette machine"}), now_iso()))
            con.commit()
            job = row_to_dict(con.execute("SELECT * FROM simulation_jobs WHERE id=?", (cur.lastrowid,)).fetchone())
            return JSONResponse(job, status_code=202)
        job_name = name or f"cavity_{cells_per_side}x{cells_per_side}"
        cur = con.execute(
            "INSERT INTO simulation_jobs(project_id,document_id,solver,status,created_at) VALUES(?,?,?,'en_cours',?)",
            (project_id, None, "openfoam", now_iso()))
        job_id = cur.lastrowid
        con.commit()
    finally:
        con.close()

    out_dir = STORAGE / "projects" / str(project_id) / "cfd" / f"job{job_id}"
    params = {"size_mm": size_mm, "cells_per_side": cells_per_side, "end_time_s": end_time_s,
              "lid_speed_m_s": lid_speed_m_s, "nu_m2_s": nu_m2_s}
    result = {"ok": False, "error": "non lance"}
    doc_ids = {}
    try:
        result = run_cfd_worker(out_dir, job_name, params)
    except HTTPException:
        con = get_db()
        try:
            con.execute("UPDATE simulation_jobs SET status='echec', result_json=? WHERE id=?",
                        (json.dumps({"error": "CFD en echec"})[:20000], job_id))
            con.commit()
        finally:
            con.close()
        raise
    except Exception as e:  # worker parti ou timeout : job en echec, serveur intact
        result = {"ok": False, "error": str(e)[:500]}
    con = get_db()
    try:
        if result.get("ok"):
            result_dir = out_dir / job_name
            zpath = out_dir / f"{job_name}.zip"
            if result_dir.exists():
                shutil.make_archive(str(zpath.with_suffix("")), "zip", root_dir=str(result_dir))
            if zpath.exists():
                data = zpath.read_bytes()
                rel = str(zpath.relative_to(ROOT)) if zpath.is_relative_to(ROOT) else str(zpath)
                cur = con.execute(
                    "INSERT INTO documents(project_id,part_id,filename,kind,sha256,size_bytes,storage_path,created_at)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    (project_id, None, zpath.name, "CFD_CASE", hashlib.sha256(data).hexdigest(), len(data), rel, now_iso()))
                doc_ids["case_zip"] = cur.lastrowid
            res_path = out_dir / f"{job_name}_result.json"
            res_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            data = res_path.read_bytes()
            rel = str(res_path.relative_to(ROOT)) if res_path.is_relative_to(ROOT) else str(res_path)
            cur = con.execute(
                "INSERT INTO documents(project_id,part_id,filename,kind,sha256,size_bytes,storage_path,created_at)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (project_id, None, res_path.name, "CFD_RESULT", hashlib.sha256(data).hexdigest(), len(data), rel, now_iso()))
            doc_ids["result"] = cur.lastrowid
            status = "termine"
        else:
            status = "echec"
        con.execute("UPDATE simulation_jobs SET status=?, result_json=? WHERE id=?",
                    (status, json.dumps(result)[:20000], job_id))
        log_audit(con, "cfd.run", "simulation_job", job_id,
                  {"project_id": project_id, "status": status, "name": job_name})
        con.commit()
        job = row_to_dict(con.execute("SELECT * FROM simulation_jobs WHERE id=?", (job_id,)).fetchone())
    finally:
        con.close()
    return {"job": job, "result": result, "document_ids": doc_ids}


# ------------------------------------------------------------------ IA gardee (Phase 10)
def propose_from_prompt(prompt: str):
    low = prompt.lower()
    if any(k in low for k in ("boitier", "boîte", "enclosure", "coffret")):
        template = "boitier"; params = {"length": 100, "width": 70, "height": 40, "wall": 3}
    elif any(k in low for k in ("arbre", "axe", "shaft", "cylindre")):
        template = "arbre"; params = {"diameter": 20, "length": 100, "shoulder_d": 30, "shoulder_l": 20}
    elif any(k in low for k in ("support", "bracket", "equerre", "équerre", "fixation")):
        template = "support"; params = {"length": 80, "width": 40, "height": 50, "thickness": 5, "hole_d": 6, "holes": 2}
    else:
        template = "plaque"; params = {"length": 80, "width": 40, "thickness": 5, "hole_d": 6, "holes": 2}
    m = re.search(r"(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)", low)
    if m and template in ("plaque", "boitier"):
        params["length"], params["width"] = float(m.group(1)), float(m.group(2))
        params["thickness" if template == "plaque" else "height"] = float(m.group(3))
    mh = re.search(r"(\d+)\s*trou", low)
    if mh and template in ("plaque", "support"):
        params["holes"] = int(mh.group(1))
    script = (
        f"# Proposition ({template}) - a valider humainement, rien n'est execute automatiquement\n"
        f"# Parametres: {json.dumps(params)}\n"
        f"# Generation via l'endpoint POST /api/ai/proposals/{{id}}/execute (worker isole, timeout)\n"
    )
    return template, params, script


class AiProposeRequest(BaseModel):
    prompt: str


@app.post("/api/projects/{project_id}/ai/propose")
def ai_propose(project_id: int, body: AiProposeRequest):
    template, params, script = propose_from_prompt(body.prompt)
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        cur = con.execute(
            "INSERT INTO ai_proposals(project_id,prompt,template,params_json,script_text,status,created_at) VALUES(?,?,?,?,?,'propose',?)",
            (project_id, body.prompt, template, json.dumps(params), script, now_iso()))
        log_audit(con, "ai.propose", "ai_proposal", cur.lastrowid, {"template": template})
        con.commit()
        return row_to_dict(con.execute("SELECT * FROM ai_proposals WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()


@app.post("/api/ai/proposals/{proposal_id}/execute")
def ai_execute(proposal_id: int, part_name: str):
    con = get_db()
    try:
        ensure_platform_tables(con)
        prop = con.execute("SELECT * FROM ai_proposals WHERE id=?", (proposal_id,)).fetchone()
        if not prop:
            raise HTTPException(404, "Proposition introuvable")
        if prop["status"] != "propose":
            raise HTTPException(409, "Proposition deja traitee")
        project_id, template = prop["project_id"], prop["template"]
        params = json.loads(prop["params_json"] or "{}")
    finally:
        con.close()
    result = perform_cad_generation(project_id, template, part_name.strip(), params)
    con = get_db()
    try:
        con.execute("UPDATE ai_proposals SET status='execute' WHERE id=?", (proposal_id,))
        log_audit(con, "ai.execute", "ai_proposal", proposal_id, {"part_name": part_name})
        con.commit()
    finally:
        con.close()
    return {"proposal_id": proposal_id, **result}


# ------------------------------------------------------------------ Automobile (Phase 11)
class RequirementCreate(BaseModel):
    reference: str
    text: str
    part_id: int | None = None


@app.post("/api/projects/{project_id}/requirements")
def create_requirement(project_id: int, body: RequirementCreate):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        cur = con.execute(
            "INSERT INTO requirements(project_id,reference,text,part_id,created_at) VALUES(?,?,?,?,?)",
            (project_id, body.reference.strip(), body.text.strip(), body.part_id, now_iso()))
        con.commit()
        return row_to_dict(con.execute("SELECT * FROM requirements WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()


@app.get("/api/projects/{project_id}/traceability")
def traceability(project_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        rows = con.execute(
            """SELECT r.*, p.name AS part_name FROM requirements r
               LEFT JOIN parts p ON p.id=r.part_id WHERE r.project_id=? ORDER BY r.id""",
            (project_id,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def parse_dbc(text: str):
    messages = []
    current = None
    bo = re.compile(r"^BO_\s+(\d+)\s+(\S+)\s*:\s*(\d+)\s+(\S+)", re.M)
    sg = re.compile(r"^\s*SG_\s+(\S+)\s*:\s*(\d+)\|(\d+)@\d+[+-]?\s*\(([^,]+),([^)]+)\)\s*(\S+)?", re.M)
    events = []
    for m in bo.finditer(text):
        events.append((m.start(), "BO", m))
    for m in sg.finditer(text):
        events.append((m.start(), "SG", m))
    for _, kind, m in sorted(events, key=lambda e: e[0]):
        if kind == "BO":
            current = {"can_id": int(m.group(1)), "name": m.group(2),
                       "dlc": int(m.group(3)), "sender": m.group(4), "signals": []}
            messages.append(current)
        elif current is not None:
            try:
                factor = float(m.group(4)); offset = float(m.group(5))
            except ValueError:
                factor, offset = 1.0, 0.0
            current["signals"].append({
                "name": m.group(1), "start_bit": int(m.group(2)), "length": int(m.group(3)),
                "factor": factor, "offset": offset, "unit": m.group(6) or "",
            })
    return messages


@app.post("/api/projects/{project_id}/can/import-dbc")
async def import_dbc(project_id: int, file: UploadFile = File(...)):
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Fichier trop volumineux")
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise HTTPException(422, "DBC non UTF-8")
    messages = parse_dbc(text)
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        n_signals = 0
        for msg in messages:
            cur = con.execute(
                """INSERT INTO can_messages(project_id,can_id,name,dlc,sender) VALUES(?,?,?,?,?)
                   ON CONFLICT(project_id,can_id,name) DO UPDATE SET dlc=excluded.dlc, sender=excluded.sender
                   RETURNING id""",
                (project_id, msg["can_id"], msg["name"], msg["dlc"], msg["sender"]))
            mid = cur.fetchone()[0]
            con.execute("DELETE FROM can_signals WHERE message_id=?", (mid,))
            for s in msg["signals"]:
                con.execute(
                    "INSERT INTO can_signals(message_id,name,start_bit,length,factor,offset,unit) VALUES(?,?,?,?,?,?,?)",
                    (mid, s["name"], s["start_bit"], s["length"], s["factor"], s["offset"], s["unit"]))
                n_signals += 1
        log_audit(con, "can.import_dbc", "project", project_id,
                  {"messages": len(messages), "signals": n_signals})
        con.commit()
    finally:
        con.close()
    return {"messages": len(messages), "signals": n_signals}


@app.get("/api/projects/{project_id}/can/messages")
def can_messages(project_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        msgs = [dict(r) for r in con.execute(
            "SELECT * FROM can_messages WHERE project_id=? ORDER BY can_id", (project_id,)).fetchall()]
        for m in msgs:
            m["signals"] = [dict(r) for r in con.execute(
                "SELECT * FROM can_signals WHERE message_id=? ORDER BY start_bit", (m["id"],)).fetchall()]
        return msgs
    finally:
        con.close()


@app.get("/api/projects/{project_id}/export-package")
def export_package(project_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        proj = get_project_or_404(con, project_id)
        bom = bom_csv_text(con, project_id)
        docs = [dict(r) for r in con.execute(
            "SELECT * FROM documents WHERE project_id=? ORDER BY id", (project_id,)).fetchall()]
    finally:
        con.close()
    buf = io.BytesIO()
    lines = [f"Package fournisseur - {proj['name']} - {now_iso()}", ""]
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("BOM.csv", bom)
        for d in docs:
            p = (ROOT / d["storage_path"]).resolve()
            if p.is_relative_to(STORAGE.resolve()) and p.exists():
                z.write(p, f"documents/{p.name}")
                lines.append(f"{d['kind']} {d['filename']} sha256={d['sha256']}")
        z.writestr("MANIFEST.txt", "\n".join(lines) + "\n")
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="package_projet_{project_id}.zip"'})


# ------------------------------------------------------------------ Mise en plan PDF (Phase 7)
@app.get("/api/parts/{part_id}/drawing.pdf")
def drawing_pdf(part_id: int):
    """Plan PDF A4 avec cartouche: vues ortho schematiques (boite englobante)
    + dimensions. Le DXF de projection (worker CAD) reste la source 2D precise."""
    con = get_db()
    try:
        ensure_platform_tables(con)
        part = con.execute("SELECT * FROM parts WHERE id=?", (part_id,)).fetchone()
        if not part:
            raise HTTPException(404, "Piece introuvable")
        proj = get_project_or_404(con, part["project_id"])
        rev = con.execute(
            "SELECT * FROM revisions WHERE part_id=? ORDER BY revision_no DESC LIMIT 1", (part_id,)).fetchone()
        geom = {}
        if rev and rev["geometry_json"]:
            try:
                geom = json.loads(rev["geometry_json"])
            except json.JSONDecodeError:
                geom = {}
    finally:
        con.close()
    size = geom.get("size_mm") or []
    if len(size) != 3:
        raise HTTPException(422, "Aucune geometrie generee pour cette piece (genere un template CAD d'abord)")
    try:
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.units import mm
        from reportlab.pdfgen import canvas
    except ImportError:
        raise HTTPException(503, "reportlab non installe dans l'environnement du serveur")
    L, W, H = [float(v) for v in size]
    page_w, page_h = landscape(A4)
    project_id = part["project_id"]
    out_dir = STORAGE / "projects" / str(project_id) / "drawings"
    out_dir.mkdir(parents=True, exist_ok=True)
    rev_no = rev["revision_no"] if rev else part["revision_no"] or 1
    filename = f"{part['name']}_rev{rev_no}_plan.pdf"
    out_path = out_dir / filename
    # echelle: tenir la plus grande dimension dans ~170 mm de zone de dessin
    scale = min(1.0, 170.0 / max(L, W, H, 1.0))
    scale_txt = "1:1" if scale >= 0.999 else f"~1:{round(1.0 / scale)}"
    c = canvas.Canvas(str(out_path), pagesize=landscape(A4))
    c.setTitle(f"Plan {part['name']} rev{rev_no}")
    c.setStrokeColorRGB(0.1, 0.1, 0.1); c.setLineWidth(0.8)
    c.rect(10 * mm, 10 * mm, page_w - 20 * mm, page_h - 20 * mm)
    c.setFont("Helvetica", 13)
    c.drawString(15 * mm, page_h - 16 * mm, f"MISE EN PLAN — {part['name']} rev.{rev_no}")

    def view(x_mm, y_top_mm, w_mm, h_mm, label, dims):
        x, y = x_mm * mm, y_top_mm * mm - h_mm * scale * mm
        c.setLineWidth(0.6)
        c.rect(x, y, w_mm * scale * mm, h_mm * scale * mm)
        c.setFont("Helvetica", 9)
        c.drawString(x, y - 5 * mm, f"{label} : {dims}")

    top_y = page_h / mm - 28
    view(15, top_y, L, W, "Vue dessus", f"{L:.1f} x {W:.1f} mm")
    view(15, top_y - 62, L, H, "Vue face", f"{L:.1f} x {H:.1f} mm")
    view(15 + L * scale + 18, top_y, W, H, "Vue cote", f"{W:.1f} x {H:.1f} mm")
    c.setFont("Helvetica", 8)
    c.drawString(15 * mm, 22 * mm,
                 "Vues ortho schematiques depuis la boite englobante; contour precis: DXF de projection du worker CAD.")
    # cartouche
    bx, by, bw, bh = page_w - 92 * mm, 10 * mm, 82 * mm, 34 * mm
    c.setLineWidth(0.8); c.rect(bx, by, bw, bh)
    c.setFont("Helvetica", 9)
    rows = [
        f"Projet : {proj['name']}",
        f"Piece : {part['name']}   Revision : {rev_no}",
        f"Echelle : {scale_txt}   Format : A4 paysage",
        f"Dimensions : {L:.1f} x {W:.1f} x {H:.1f} mm",
        f"Date : {now_iso()}   Outil : Projet CAO local",
    ]
    for i, r in enumerate(rows):
        c.drawString(bx + 3 * mm, by + bh - 8 * mm - i * 5.5 * mm, r)
    c.showPage(); c.save()
    digest = hashlib.sha256(out_path.read_bytes()).hexdigest()
    rel = str(out_path.relative_to(ROOT)) if out_path.is_relative_to(ROOT) else str(out_path)
    con = get_db()
    try:
        cur = con.execute(
            "INSERT INTO documents(project_id,part_id,filename,kind,sha256,size_bytes,storage_path,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (project_id, part_id, filename, "PDF", digest, out_path.stat().st_size, rel, now_iso()))
        log_audit(con, "drawing.pdf", "part", part_id, {"document_id": cur.lastrowid, "scale": scale_txt})
        con.commit()
    finally:
        con.close()
    return FileResponse(out_path, media_type="application/pdf", filename=filename)


# ---------------------------------------------------------------- ECAD KiCad
def _sexpr_tokens(text):
    toks, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "(" or c == ")":
            toks.append(c)
            i += 1
        elif c == '"':
            j = i + 1
            buf = []
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                elif text[j] == '"':
                    break
                else:
                    buf.append(text[j])
                    j += 1
            toks.append('"' + "".join(buf) + '"')
            i = j + 1
        else:
            j = i
            while j < n and text[j] not in " \t\r\n()":
                j += 1
            toks.append(text[i:j])
            i = j
    return toks


def _parse_sexpr(text):
    root, stack = [], []
    cur = root
    for tok in _sexpr_tokens(text):
        if tok == "(":
            node = []
            cur.append(node)
            stack.append(cur)
            cur = node
        elif tok == ")":
            if not stack:
                raise ValueError("Parenthese fermante en trop")
            cur = stack.pop()
        else:
            cur.append(tok)
    if stack:
        raise ValueError("Parenthese non fermee")
    return root


def _sexpr_all(node, head, out=None):
    if out is None:
        out = []
    if isinstance(node, list):
        if node and node[0] == head:
            out.append(node)
        for ch in node:
            _sexpr_all(ch, head, out)
    return out


def _sexpr_child(node, head):
    if isinstance(node, list):
        for ch in node:
            if isinstance(ch, list) and ch and ch[0] == head:
                return ch
    return None


def _unq(tok):
    return tok[1:-1] if isinstance(tok, str) and len(tok) >= 2 and tok[0] == '"' else tok


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def parse_kicad_pcb(text):
    """Parse un .kicad_pcb (S-expression) : empreintes, contour Edge.Cuts, epaisseur."""
    tree = _parse_sexpr(text)
    top = tree[0] if tree else []
    footprints = []
    for fp in _sexpr_all(top, "footprint"):
        libname = _unq(fp[1]) if len(fp) > 1 else "?"
        ref, val = "?", ""
        for prop in _sexpr_all(fp, "property"):
            if len(prop) > 2:
                pname = _unq(prop[1])
                if pname == "Reference":
                    ref = _unq(prop[2])
                elif pname == "Value":
                    val = _unq(prop[2])
        at = _sexpr_child(fp, "at")
        footprints.append({
            "library": libname, "reference": ref, "value": val,
            "x_mm": _f(at[1]) if at and len(at) > 1 else None,
            "y_mm": _f(at[2]) if at and len(at) > 2 else None,
            "layer": _unq(_sexpr_child(fp, "layer")[1]) if _sexpr_child(fp, "layer") and len(_sexpr_child(fp, "layer")) > 1 else ""})
    pts = []
    for head in ("gr_line", "gr_rect", "gr_circle", "gr_arc", "gr_poly"):
        for item in _sexpr_all(top, head):
            lay = _sexpr_child(item, "layer")
            if not lay or len(lay) < 2 or _unq(lay[1]) != "Edge.Cuts":
                continue
            for sub in ("start", "end", "at", "mid"):
                p = _sexpr_child(item, sub)
                if p and len(p) > 2:
                    pts.append((_f(p[1]), _f(p[2])))
            rnd = _sexpr_child(item, "radius")
            ctr = _sexpr_child(item, "at")
            if rnd and ctr and len(rnd) > 1 and len(ctr) > 2:
                r = _f(rnd[1])
                pts += [(_f(ctr[1]) - r, _f(ctr[2]) - r), (_f(ctr[1]) + r, _f(ctr[2]) + r)]
    bbox = None
    if pts:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        bbox = {"x_min": round(min(xs), 3), "x_max": round(max(xs), 3),
                "y_min": round(min(ys), 3), "y_max": round(max(ys), 3),
                "size_x_mm": round(max(xs) - min(xs), 3), "size_y_mm": round(max(ys) - min(ys), 3)}
    thickness = None
    m = re.search(r"\(thickness\s+([\d.]+)\)", text)
    if m:
        thickness = _f(m.group(1))
    return {"footprints": footprints, "footprint_count": len(footprints),
            "board_bbox_mm": bbox, "thickness_mm": thickness}


def find_kicad_cli():
    """Localise kicad-cli : variable d'env, emplacements d'installation Windows connus, PATH."""
    env = os.environ.get("KICAD_CLI_PATH")
    cands = []
    if env:
        cands.append(Path(env))
    home = Path.home()
    for ver in ("10.0", "9.0", "8.0"):
        cands += [Path(f"C:/Program Files/KiCad/{ver}/bin/kicad-cli.exe"),
                  home / "AppData" / "Local" / "Programs" / "KiCad" / ver / "bin" / "kicad-cli.exe",
                  Path("C:/KiCad/bin/kicad-cli.exe")]
    which = shutil.which("kicad-cli") or shutil.which("kicad-cli.exe")
    if which:
        cands.append(Path(which))
    for c in cands:
        if c.exists():
            return str(c)
    return None


def export_pcb_step(cli: str, board: Path, out_step: Path) -> bool:
    """Exporte le STEP 3D d'une carte via kicad-cli (sous-processus, delai limite)."""
    try:
        proc = subprocess.run([cli, "pcb", "export", "step", "--output", str(out_step), str(board)],
                              capture_output=True, text=True, timeout=300)
        return proc.returncode == 0 and out_step.exists() and out_step.stat().st_size > 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@app.post("/api/projects/{project_id}/ecad/import-kicad")
async def import_kicad(project_id: int, file: UploadFile = File(...)):
    """Importe un .kicad_pcb/.kicad_sch : document ECAD + BOM synthetisee depuis les empreintes."""
    safe_name = Path(file.filename or "board.kicad_pcb").name
    ext = Path(safe_name).suffix.lower()
    if ext not in (".kicad_pcb", ".kicad_sch"):
        raise HTTPException(422, "Fichier KiCad attendu (.kicad_pcb ou .kicad_sch)")
    dest_dir = (STORAGE / "projects" / str(project_id)).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / safe_name
    if not dest.resolve().is_relative_to(STORAGE.resolve()):
        raise HTTPException(422, "Chemin refuse")
    h, size, too_big = hashlib.sha256(), 0, False
    with open(dest, "wb") as out:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                too_big = True
                break
            out.write(chunk)
            h.update(chunk)
    if too_big:
        dest.unlink(missing_ok=True)
        raise HTTPException(413, "Fichier trop volumineux")
    text = dest.read_text(encoding="utf-8", errors="replace")
    warnings = []
    summary = {}
    try:
        if ext == ".kicad_pcb":
            summary = parse_kicad_pcb(text)
        else:
            tree = _parse_sexpr(text)
            syms = [s for s in _sexpr_all(tree, "symbol") if _sexpr_child(s, "lib_id")]
            summary = {"symbol_count": len(syms),
                       "symbols": [_unq(_sexpr_child(s, "lib_id")[1]) for s in syms[:500] if len(_sexpr_child(s, "lib_id")) > 1]}
    except ValueError as e:
        warnings.append(f"Parse S-expression echoue: {e}")
        summary = {}
    rel = str(dest.relative_to(ROOT)) if dest.is_relative_to(ROOT) else str(dest)
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        cur = con.execute(
            "INSERT INTO documents(project_id,part_id,filename,kind,sha256,size_bytes,storage_path,created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (project_id, None, safe_name, EXT_TO_KIND.get(ext, "ECAD"), h.hexdigest(), size, rel, now_iso()))
        doc_id = cur.lastrowid
        bom_created = 0
        if ext == ".kicad_pcb" and summary.get("footprints") is not None:
            agg = {}
            for fp in summary["footprints"]:
                key = (fp["library"], fp["value"])
                agg.setdefault(key, []).append(fp["reference"])
            con.execute("DELETE FROM bom_items WHERE project_id=? AND notes LIKE 'ECAD import%'", (project_id,))
            for (libname, val), refs in agg.items():
                label = libname + (f" ({val})" if val else "")
                con.execute(
                    "INSERT INTO bom_items(project_id,parent_part_id,child_name,quantity,unit,notes,created_at)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (project_id, None, label[:200], len(refs), "piece",
                     f"ECAD import {safe_name} refs={','.join(refs[:12])}", now_iso()))
                bom_created += 1
        step_doc_id = None
        if ext == ".kicad_pcb":
            cli = find_kicad_cli()
            if cli:
                out_step = dest_dir / (dest.stem + "_kicad.step")
                if export_pcb_step(cli, dest, out_step):
                    step_doc_id = con.execute(
                        "INSERT INTO documents(project_id,part_id,filename,kind,sha256,size_bytes,storage_path,created_at)"
                        " VALUES(?,?,?,?,?,?,?,?)",
                        (project_id, None, out_step.name, "PCB_STEP",
                         hashlib.sha256(out_step.read_bytes()).hexdigest(), out_step.stat().st_size,
                         str(out_step.relative_to(ROOT)) if out_step.is_relative_to(ROOT) else str(out_step),
                         now_iso())).lastrowid
                else:
                    warnings.append("kicad-cli present mais export STEP PCB echoue (voir logs KiCad)")
            else:
                warnings.append("kicad-cli absent : STEP PCB non genere (import S-expression seul)")
        log_audit(con, "ecad.import_kicad", "document", doc_id,
                  {"project_id": project_id, "file": safe_name, "bom_lines": bom_created,
                   "step_document_id": step_doc_id})
        con.commit()
    finally:
        con.close()
    return {"document_id": doc_id, "filename": safe_name, "sha256": h.hexdigest(),
            "size_bytes": size, "bom_lines_created": bom_created,
            "footprint_count": summary.get("footprint_count"),
            "symbol_count": summary.get("symbol_count"),
            "board_bbox_mm": summary.get("board_bbox_mm"),
            "thickness_mm": summary.get("thickness_mm"),
            "footprints": summary.get("footprints", [])[:500],
            "symbols": summary.get("symbols", [])[:500],
            "step_exported": step_doc_id is not None,
            "step_document_id": step_doc_id,
            "warnings": warnings}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/dashboard")
def dashboard():
    return FileResponse(STATIC / "dashboard.html")


@app.get("/agent")
def agent_page():
    return FileResponse(STATIC / "agent.html")


if STATIC.exists():
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

advanced_plm.register_routes(app)
agent.register_routes(app)
freecad_bridge.register_routes(app)


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PROJET_CAO_PORT", "8765"))
    print(f"Projet CAO demarre sur http://127.0.0.1:{port} (DB: {DB_PATH})", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port)
