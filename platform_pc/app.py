"""
Projet CAO - Plateforme PC type CATIA (socle etape 1)
Backend local: FastAPI + SQLite (master.db)
Lancer (WSL/Linux):  python3 -m uvicorn app:app --host 127.0.0.1 --port 8765
Lancer (Windows):    double-clic Demarrer_Projet_CAO.bat
Puis ouvrir:         http://127.0.0.1:8765
"""
import hashlib
import json
import logging
import logging.handlers
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE = Path(__file__).resolve().parent
DB_PATH = BASE.parent / "master.db"
STORAGE = BASE.parent / "storage"
STATIC = BASE / "static"

app = FastAPI(title="Projet CAO - Plateforme PC", version="0.1.0")

# Phase 0.4 : logs applicatifs dans platform_pc/logs/server.log
LOG_DIR = BASE / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    handlers=[logging.handlers.RotatingFileHandler(
        LOG_DIR / "server.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )],
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("projet_cao")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_db():
    if not DB_PATH.exists():
        raise HTTPException(500, f"Base introuvable: {DB_PATH}")
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def ensure_platform_tables(con):
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS projects (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          name TEXT NOT NULL UNIQUE,
          description TEXT DEFAULT '',
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS parts (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          name TEXT NOT NULL,
          parameters_json TEXT DEFAULT '{}',
          created_at TEXT NOT NULL,
          UNIQUE(project_id, name)
        );
        CREATE TABLE IF NOT EXISTS documents (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          part_id INTEGER REFERENCES parts(id) ON DELETE SET NULL,
          filename TEXT NOT NULL,
          kind TEXT DEFAULT 'AUTRE',
          sha256 TEXT NOT NULL,
          size_bytes INTEGER NOT NULL DEFAULT 0,
          storage_path TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_parts_project ON parts(project_id);
        CREATE INDEX IF NOT EXISTS idx_docs_project ON documents(project_id);
        """
    )
    n = con.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
    if n == 0:
        ts = now_iso()
        con.execute(
            "INSERT INTO projects(name, description, created_at, updated_at) VALUES(?,?,?,?)",
            ("Plateforme CAO type CATIA", "Premier projet cree automatiquement par le socle PC", ts, ts),
        )


@app.on_event("startup")
def startup():
    logger.info("Demarrage Projet CAO - db=%s", DB_PATH)
    con = get_db()
    try:
        ensure_platform_tables(con)
        con.commit()
    finally:
        con.close()


def row_to_dict(r):
    return dict(r) if r is not None else None


@app.get("/api/health")
def health():
    con = get_db()
    try:
        repos = con.execute("SELECT COUNT(*) FROM repos").fetchone()[0]
        return {"status": "ok", "db": str(DB_PATH), "repos": repos, "time": now_iso()}
    finally:
        con.close()


@app.get("/api/stats")
def stats():
    con = get_db()
    try:
        ensure_platform_tables(con)
        return {
            "repos": con.execute("SELECT COUNT(*) FROM repos").fetchone()[0],
            "categories": con.execute("SELECT COUNT(*) FROM categories").fetchone()[0],
            "total_stars": con.execute("SELECT COALESCE(SUM(stars),0) FROM repos").fetchone()[0],
            "projects": con.execute("SELECT COUNT(*) FROM projects").fetchone()[0],
            "parts": con.execute("SELECT COUNT(*) FROM parts").fetchone()[0],
            "documents": con.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
        }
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


@app.get("/api/repos")
def repos(
    category: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    con = get_db()
    try:
        sql = """
            SELECT id, full_name, html_url, description, language, stars, forks,
                   license_spdx, pushed_at, category_code
            FROM repos WHERE 1=1
        """
        args = []
        if category:
            sql += " AND category_code = ?"
            args.append(category)
        if search:
            sql += " AND (full_name LIKE ? OR description LIKE ?)"
            args += [f"%{search}%", f"%{search}%"]
        sql += " ORDER BY category_code, stars DESC LIMIT ? OFFSET ?"
        args += [limit, offset]
        return [dict(r) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()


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
               FROM projects p
               LEFT JOIN parts pa ON pa.project_id=p.id
               LEFT JOIN documents d ON d.project_id=p.id
               GROUP BY p.id ORDER BY p.id"""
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
            cur = con.execute(
                "INSERT INTO projects(name, description, created_at, updated_at) VALUES(?,?,?,?)",
                (name, body.description, ts, ts),
            )
            con.commit()
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Un projet avec ce nom existe deja")
        return row_to_dict(con.execute("SELECT * FROM projects WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()


class PartCreate(BaseModel):
    name: str
    parameters: dict = {}


@app.get("/api/projects/{project_id}/parts")
def list_parts(project_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        if not con.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "Projet introuvable")
        return [dict(r) for r in con.execute(
            "SELECT * FROM parts WHERE project_id=? ORDER BY id", (project_id,)
        ).fetchall()]
    finally:
        con.close()


@app.post("/api/projects/{project_id}/parts")
def create_part(project_id: int, body: PartCreate):
    con = get_db()
    try:
        ensure_platform_tables(con)
        if not con.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "Projet introuvable")
        try:
            cur = con.execute(
                "INSERT INTO parts(project_id, name, parameters_json, created_at) VALUES(?,?,?,?)",
                (project_id, body.name.strip(), json.dumps(body.parameters), now_iso()),
            )
            con.commit()
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Une piece avec ce nom existe deja dans ce projet")
        return row_to_dict(con.execute("SELECT * FROM parts WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()


@app.get("/api/projects/{project_id}/documents")
def list_documents(project_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        return [dict(r) for r in con.execute(
            "SELECT * FROM documents WHERE project_id=? ORDER BY id DESC", (project_id,)
        ).fetchall()]
    finally:
        con.close()


@app.post("/api/projects/{project_id}/upload")
async def upload_document(project_id: int, file: UploadFile = File(...), kind: str = Form("AUTRE")):
    con = get_db()
    try:
        ensure_platform_tables(con)
        if not con.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "Projet introuvable")
    finally:
        con.close()
    safe_name = Path(file.filename or "fichier").name
    if not safe_name:
        raise HTTPException(422, "Nom de fichier vide")
    dest_dir = STORAGE / "projects" / str(project_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / safe_name
    h = hashlib.sha256()
    size = 0
    with open(dest, "wb") as out:
        while chunk := await file.read(1024 * 1024):
            out.write(chunk)
            h.update(chunk)
            size += len(chunk)
    rel = str(dest.relative_to(BASE.parent))
    con = get_db()
    try:
        cur = con.execute(
            "INSERT INTO documents(project_id, filename, kind, sha256, size_bytes, storage_path, created_at) VALUES(?,?,?,?,?,?,?)",
            (project_id, safe_name, kind.upper(), h.hexdigest(), size, rel, now_iso()),
        )
        con.commit()
        return row_to_dict(con.execute("SELECT * FROM documents WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


if STATIC.exists():
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
