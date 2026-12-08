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

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

if getattr(sys, "frozen", False):
    BASE = Path(sys.executable).resolve().parent
    _DEFAULT_DB = BASE / "master.db"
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
        CREATE INDEX IF NOT EXISTS idx_parts_project ON parts(project_id);
        CREATE INDEX IF NOT EXISTS idx_docs_project ON documents(project_id);
        CREATE INDEX IF NOT EXISTS idx_docs_part ON documents(part_id);
        CREATE INDEX IF NOT EXISTS idx_rev_part ON revisions(part_id);
        CREATE INDEX IF NOT EXISTS idx_bom_project ON bom_items(project_id);
        CREATE INDEX IF NOT EXISTS idx_asm_items ON assembly_items(assembly_id);
        CREATE INDEX IF NOT EXISTS idx_req_project ON requirements(project_id);
        """
    )
    _add_column(con, "parts", "revision_no", "INTEGER DEFAULT 1")
    _add_column(con, "parts", "status", "TEXT DEFAULT 'brouillon'")
    _add_column(con, "parts", "updated_at", "TEXT")
    _add_column(con, "revisions", "geometry_json", "TEXT DEFAULT '{}'")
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

        return {
            "repos": count("repos"), "categories": count("categories"),
            "total_stars": con.execute("SELECT COALESCE(SUM(stars),0) FROM repos").fetchone()[0],
            "projects": count("projects"), "parts": count("parts"),
            "documents": count("documents"), "revisions": count("revisions"),
            "bom_items": count("bom_items"), "assemblies": count("assemblies"),
            "requirements": count("requirements"), "ai_proposals": count("ai_proposals"),
            "schema_version": SCHEMA_VERSION,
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
def repos(category: str | None = Query(default=None), search: str | None = Query(default=None),
          limit: int = Query(default=200, ge=1, le=500), offset: int = Query(default=0, ge=0)):
    con = get_db()
    try:
        sql = ("SELECT id, full_name, html_url, description, language, stars, forks,"
               " license_spdx, pushed_at, category_code FROM repos WHERE 1=1")
        args = []
        if category:
            sql += " AND category_code = ?"; args.append(category)
        if search:
            sql += " AND (full_name LIKE ? OR description LIKE ?)"; args += [f"%{search}%", f"%{search}%"]
        sql += " ORDER BY category_code, stars DESC LIMIT ? OFFSET ?"; args += [limit, offset]
        return [dict(r) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()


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
    return sys.executable


def run_cad_worker(spec: dict, project_id: int) -> dict:
    script = BASE / "tools" / "cad_generate.py"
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


# ------------------------------------------------------------------ Simulation (infra Phase 8)
@app.post("/api/projects/{project_id}/simulations")
def create_simulation(project_id: int, document_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        get_project_or_404(con, project_id)
        if not con.execute("SELECT 1 FROM documents WHERE id=? AND project_id=?",
                           (document_id, project_id)).fetchone():
            raise HTTPException(404, "Document introuvable dans ce projet")
        ccx = os.environ.get("CCX_PATH") or shutil.which("ccx")
        if not ccx:
            cur = con.execute(
                "INSERT INTO simulation_jobs(project_id,document_id,solver,status,result_json,created_at) VALUES(?,?,?,'bloque_dependance',?,?)",
                (project_id, document_id, "calculix",
                 json.dumps({"error": "CalculiX (ccx) non installe sur cette machine"}), now_iso()))
            con.commit()
            job = row_to_dict(con.execute("SELECT * FROM simulation_jobs WHERE id=?", (cur.lastrowid,)).fetchone())
            return JSONResponse(job, status_code=202)
        cur = con.execute(
            "INSERT INTO simulation_jobs(project_id,document_id,solver,status,created_at) VALUES(?,?,?,'cree',?)",
            (project_id, document_id, "calculix", now_iso()))
        con.commit()
        return row_to_dict(con.execute("SELECT * FROM simulation_jobs WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        con.close()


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


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


if STATIC.exists():
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
