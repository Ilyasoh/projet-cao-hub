"""PLM avance (explosion multi-niveaux, where-used, diff de revisions, flux de changement)
et macros (recipes automatisees en etapes, journalisees en audit).

Extension sans casser la schema v2 : deux tables (change_requests, macro_runs) plus
des index. Les macros sont des fichiers JSON dans macros/ ; on peut en ajouter
sans modifier le code.
"""
import csv
import hashlib
import io
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

MACRO_DIR = Path(__file__).resolve().parent / "macros"


def _macro_dirs():
    """Dossiers de macros : source, puis dossier de l'exe (build one-dir)."""
    cands = [MACRO_DIR]
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        cands += [exe_dir / "macros", exe_dir / "_internal" / "macros"]
    return cands


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------ schema
def ensure_extension(con):
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS change_requests (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          reference TEXT NOT NULL, title TEXT NOT NULL, description TEXT DEFAULT '',
          part_id INTEGER REFERENCES parts(id) ON DELETE SET NULL,
          base_revision INTEGER, new_revision INTEGER,
          status TEXT DEFAULT 'propose', justification TEXT DEFAULT '',
          approver TEXT, decided_at TEXT, created_at TEXT NOT NULL,
          UNIQUE(project_id, reference));
        CREATE TABLE IF NOT EXISTS macro_runs (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          macro TEXT NOT NULL, params_json TEXT DEFAULT '{}',
          status TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
          steps_json TEXT DEFAULT '[]', error TEXT DEFAULT '');
        CREATE INDEX IF NOT EXISTS idx_cr_project ON change_requests(project_id);
        CREATE INDEX IF NOT EXISTS idx_cr_status ON change_requests(status);
        CREATE INDEX IF NOT EXISTS idx_macro_runs_project ON macro_runs(project_id);
        """
    )


# ------------------------------------------------------------------ BOM multi-niveaux
def bom_tree(con, project_id, root_part_id=None, max_level=32):
    """Arbre de la BOM (bom_items.parent_part_id -> child_name), quantites courtee
    (quantite maitresse x quantite enfant) et chemin textuel.
    L'enfant est resolu par nom vers une piece du projet; si le nom ne correspond
    pas a une piece, la ligne est une feuille. Une piece parente qui n'apparait
    jamais comme enfant est une racine implicite."""
    rows = con.execute("SELECT * FROM bom_items WHERE project_id=? ORDER BY id",
                       (project_id,)).fetchall()
    by_parent = {}
    for r in rows:
        by_parent.setdefault(r["parent_part_id"], []).append(r)

    names = {p["id"]: p["name"] for p in con.execute(
        "SELECT id, name FROM parts WHERE project_id=?", (project_id,))}
    name_to_id = {}
    for pid, nm in names.items():
        name_to_id.setdefault(nm, pid)
    child_names = {r["child_name"] for r in rows}
    implicit = {pid: nm for pid, nm in names.items()
                if pid in by_parent and nm not in child_names}

    nodes = []

    def emit(row, level, path, seen, qty=1.0):
        if row["id"] in seen:
            raise HTTPException(422, "Cycle detecte dans la BOM")
        if level > max_level:
            raise HTTPException(422, "BOM trop profonde (cycle ou donnees aberrantes)")
        rolled = round(qty * float(row["quantity"] or 0), 6)
        path2 = path + [row["child_name"]]
        child_id = name_to_id.get(row["child_name"])
        nodes.append({
            "id": row["id"], "child_name": row["child_name"], "part_id": child_id,
            "quantity": row["quantity"], "unit": row["unit"], "notes": row["notes"],
            "level": level, "path": " > ".join(path2), "quantite_totale": rolled,
            "parent_id": row["parent_part_id"], "implicit": False,
        })
        for child in by_parent.get(child_id, []):
            emit(child, level + 1, path2, seen | {row["id"]}, rolled)

    for row in by_parent.get(None, []):
        emit(row, 1, [], set(), 1.0)
    for pid, nm in implicit.items():
        nodes.append({"id": None, "child_name": nm, "part_id": pid, "quantity": 1,
                      "unit": "piece", "notes": "(piece racine)", "level": 1,
                      "path": nm, "quantite_totale": 1, "parent_id": pid, "implicit": True})
        for row in by_parent.get(pid, []):
            emit(row, 2, [nm], {("part", pid)}, 1.0)
    return nodes


def bom_export_csv(con, project_id, root_part_id=None):
    nodes = bom_tree(con, project_id, root_part_id)
    lines = ["chemin,designation,quantite,unite,niveau,quantite_totale,notes"]
    for n in nodes:
        cells = [n["path"], n["child_name"], n["quantity"], n["unit"], n["level"],
                 n["quantite_totale"], n["notes"] or ""]
        lines.append(",".join('"' + str(c).replace('"', '""') + '"' for c in cells))
    return "\n".join(lines) + "\n", nodes


# ------------------------------------------------------------------ where-used / diff
def where_used(con, part_id):
    part = con.execute("SELECT * FROM parts WHERE id=?", (part_id,)).fetchone()
    if not part:
        raise HTTPException(404, "Piece introuvable")
    assemblies = [dict(r) for r in con.execute(
        """SELECT ai.id, ai.assembly_id, a.name AS assembly_name, ai.quantity, ai.pos_x, ai.pos_y, ai.pos_z
           FROM assembly_items ai JOIN assemblies a ON a.id = ai.assembly_id
           WHERE ai.part_id=? ORDER BY a.name""", (part_id,))]
    bom_parents = []
    for r in con.execute(
            "SELECT * FROM bom_items WHERE child_name=? ORDER BY id", (part["name"],)):
        parent = con.execute("SELECT id, name FROM parts WHERE id=?", (r["parent_part_id"],)).fetchone()
        bom_parents.append({
            "source": "bom", "bom_item_id": r["id"], "parent_part_id": r["parent_part_id"],
            "parent_name": parent["name"] if parent else None,
            "child_name": r["child_name"], "quantity": r["quantity"],
        })
    return {
        "part": dict(part),
        "assemblies": assemblies,
        "bom_parents": bom_parents,
        "direct_count": len(assemblies) + len(bom_parents),
    }


def revision_diff(con, part_id, base, target=None):
    if target is None:
        target = con.execute("SELECT MAX(revision_no) FROM revisions WHERE part_id=?",
                            (part_id,)).fetchone()[0]
    if target == base:
        raise HTTPException(422, "base et revision cible identiques")
    a = con.execute("SELECT * FROM revisions WHERE part_id=? AND revision_no=?",
                    (part_id, base)).fetchone()
    b = con.execute("SELECT * FROM revisions WHERE part_id=? AND revision_no=?",
                    (part_id, target)).fetchone()
    if not a or not b:
        raise HTTPException(404, "Revision introuvable")
    changes = []

    def add(field, before, after):
        if before != after:
            changes.append({"field": field, "before": before, "after": after})

    for field in ("status", "notes", "document_id"):
        add(field, a[field], b[field])
    ga = json.loads(a["geometry_json"] or "{}")
    gb = json.loads(b["geometry_json"] or "{}")
    add("geometry.size_mm", ga.get("size_mm"), gb.get("size_mm"))
    add("geometry.is_valid", ga.get("is_valid"), gb.get("is_valid"))
    return {
        "part_id": part_id, "base": base, "target": target,
        "change_count": len(changes), "changes": changes,
    }


# ------------------------------------------------------------------ flux de changement
class ChangeRequestIn(BaseModel):
    reference: str
    title: str
    description: str = ""
    part_id: int
    base_revision: int | None = None
    justification: str = ""


class DecideIn(BaseModel):
    approver: str = ""
    reason: str = ""


def create_change_request(con, project_id, body: ChangeRequestIn):
    ref = body.reference.strip()
    title = body.title.strip()
    if not ref or not title:
        raise HTTPException(422, "reference et title sont requis")
    part = con.execute("SELECT * FROM parts WHERE id=? AND project_id=?",
                       (body.part_id, project_id)).fetchone()
    if not part:
        raise HTTPException(422, "Piece introuvable dans ce projet")
    base = body.base_revision or part["revision_no"]
    rev = con.execute("SELECT * FROM revisions WHERE part_id=? AND revision_no=?",
                      (part["id"], base)).fetchone()
    if not rev:
        raise HTTPException(422, f"Revision {base} introuvable pour {part['name']}")
    try:
        cur = con.execute(
            """INSERT INTO change_requests(project_id,reference,title,description,part_id,base_revision,status,justification,created_at)
               VALUES(?,?,?,?,?,?, 'propose',?,?)""",
            (project_id, ref, title, body.description, part["id"], base, body.justification, _now()))
        con.commit()
    except Exception as e:
        if "UNIQUE" in str(e).upper():
            raise HTTPException(409, f"Reference {ref} deja utilisee dans ce projet")
        raise
    return row_to_dict_local(con.execute("SELECT * FROM change_requests WHERE id=?", (cur.lastrowid,)).fetchone())


def row_to_dict_local(r):
    return dict(r) if r is not None else None


def _set_decision(con, cr_id, status, approver, reason, new_revision=None):
    cr = con.execute("SELECT * FROM change_requests WHERE id=?", (cr_id,)).fetchone()
    if not cr:
        raise HTTPException(404, "Changement introuvable")
    if cr["status"] != "propose":
        raise HTTPException(409, f"Changement deja decisionne ({cr['status']})")
    if status == "approuve":
        if not cr["part_id"]:
            raise HTTPException(422, "Changement sans piece liee")
        base = con.execute("SELECT * FROM revisions WHERE part_id=? AND revision_no=?",
                           (cr["part_id"], cr["base_revision"])).fetchone()
        if not base:
            raise HTTPException(422, "Revision base introuvable")
        new_rev = con.execute(
            "SELECT COALESCE(MAX(revision_no),0)+1 FROM revisions WHERE part_id=?",
            (cr["part_id"],)).fetchone()[0]
        new_revision = new_rev
        note = f"ECO {cr['reference']}" + (f" - {reason}" if reason else "")
        con.execute(
            """INSERT INTO revisions(part_id,revision_no,status,document_id,notes,geometry_json,created_at)
               VALUES(?,?,?,?,?,?,?)""",
            (cr["part_id"], new_rev, "brouillon", base["document_id"], note,
             base["geometry_json"], _now()))
        con.execute(
            "UPDATE parts SET revision_no=?, status='brouillon', updated_at=? WHERE id=?",
            (new_rev, _now(), cr["part_id"]))
        cr = dict(cr)
        cr["new_revision"] = new_rev
    con.execute(
        "UPDATE change_requests SET status=?, approver=?, decided_at=?, new_revision=? WHERE id=?",
        (status, approver, _now(), new_revision, cr_id))
    _audit(con, f"change_request.{status}", "change_request", cr_id,
           {"approver": approver, "reason": reason, "new_revision": new_revision})
    con.commit()
    return row_to_dict_local(con.execute("SELECT * FROM change_requests WHERE id=?", (cr_id,)).fetchone())


def approve_change_request(con, cr_id, approver, reason):
    return _set_decision(con, cr_id, "approuve", approver, reason)


def reject_change_request(con, cr_id, approver, reason):
    return _set_decision(con, cr_id, "refuse", approver, reason)


# ------------------------------------------------------------------ documents / schema
def inspect_document_schema(path: str):
    p = Path(path)
    if not p.exists():
        raise HTTPException(404, "Fichier introuvable")
    head = ""
    try:
        with p.open("rb") as f:
            head = f.read(400000).decode("utf-8", errors="ignore")
    except OSError:
        raise HTTPException(500, "Lecture impossible")
    m = re.search(r"FILE_SCHEMA\s*\(\s*'([^']+)'", head)
    schema = m.group(1) if m else "INCONNU"
    return {
        "filename": p.name,
        "schema": schema,
        "is_ap242": schema.upper().startswith("AP242"),
        "is_step": p.suffix.lower() in (".step", ".stp"),
    }


# ------------------------------------------------------------------ macros
def load_macros():
    out = {}
    for d in _macro_dirs():
        if not d.exists():
            continue
        for p in sorted(d.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and isinstance(data.get("steps"), list):
                out[p.stem] = {
                    "description": data.get("description", ""),
                    "defaults": data.get("defaults", {}) or {},
                    "steps": data["steps"],
                }
        if out:
            break
    return out


def _lookup(path, steps, params):
    if path == "params":
        return params
    if path == "steps":
        return steps
    if path.startswith("params."):
        cur = params
        for key in path.split(".")[1:]:
            cur = cur[key]
        return cur
    if path.startswith("steps."):
        parts = path.split(".")[1:]
        step_id, *keys = parts
        step = next((s for s in steps if s["id"] == step_id), None)
        if step is None:
            raise KeyError(f"etape inconnue: {step_id}")
        cur = step.get("result")
        for key in keys:
            cur = cur[key]
        return cur
    # forme courte: "cad.document_ids.STEP" (etape = premier segment)
    parts = path.split(".")
    step = next((s for s in steps if s["id"] == parts[0]), None)
    if step is not None:
        cur = step.get("result")
        for key in parts[1:]:
            cur = cur[key]
        return cur
    raise KeyError(f"reference inconnue: {path}")


def _resolve(value, steps, params):
    if isinstance(value, str):
        m = re.fullmatch(r"\$\{([^}]+)\}", value.strip())
        return _lookup(m.group(1), steps, params) if m else value
    if isinstance(value, dict):
        return {k: _resolve(v, steps, params) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v, steps, params) for v in value]
    return value


def _audit(con, action, entity, entity_id, details=None):
    """Journalise via le backend principal (module app charge a l'execution)."""
    try:
        import app as appmod

        appmod.log_audit(con, action, entity, entity_id, details)
    except Exception:
        pass


def _package(con, project_id):
    import app as appmod

    resp = appmod.export_package(project_id)
    body = resp.body if hasattr(resp, "body") else resp
    out_dir = appmod.STORAGE / "projects" / str(project_id) / "packages"
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = _now().replace(":", "").replace("-", "").replace("+", "").replace(".", "")
    name = f"package_projet_{project_id}_{ts}.zip"
    path = out_dir / name
    path.write_bytes(body)
    sha = hashlib.sha256(body).hexdigest()
    cur = con.execute(
        """INSERT INTO documents(project_id,part_id,filename,kind,sha256,size_bytes,storage_path,created_at)
           VALUES(?,?,?,?,?,?,?,?)""",
        (project_id, None, name, "PACKAGE", sha, len(body),
         str(path.relative_to(appmod.ROOT)), _now()))
    con.commit()
    return {"document_id": cur.lastrowid, "filename": name, "size_bytes": len(body), "sha256": sha}


def _bom_export(con, project_id):
    import app as appmod

    csv_text, nodes = bom_export_csv(con, project_id)
    out_dir = appmod.STORAGE / "projects" / str(project_id) / "packages"
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = _now().replace(":", "").replace("-", "").replace("+", "").replace(".", "")
    name = f"bom_projet_{project_id}_{ts}.csv"
    path = out_dir / name
    path.write_text(csv_text, encoding="utf-8")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    cur = con.execute(
        """INSERT INTO documents(project_id,part_id,filename,kind,sha256,size_bytes,storage_path,created_at)
           VALUES(?,?,?,?,?,?,?,?)""",
        (project_id, None, name, "BOM", sha, len(path.read_bytes()),
         str(path.relative_to(appmod.ROOT)), _now()))
    con.commit()
    return {"document_id": cur.lastrowid, "filename": name, "rows": len(nodes), "sha256": sha}


def _bom_import(con, project_id, csv_path):
    p = Path(csv_path)
    if not p.exists():
        raise HTTPException(404, "CSV introuvable")
    text = p.read_text(encoding="utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    cols = {(c or "").strip().lower(): c for c in (reader.fieldnames or [])}
    if "designation" not in cols:
        raise HTTPException(422, "Colonne 'designation' requise")
    qty_col = cols.get("quantite") or cols.get("quantity")
    unit_col = cols.get("unite") or cols.get("unit")
    notes_col = cols.get("notes")
    count = 0
    for row in reader:
        name = (row.get(cols["designation"]) or "").strip()
        if not name:
            continue
        try:
            qty = float(row.get(qty_col) or 1)
        except ValueError:
            qty = 1.0
        con.execute(
            """INSERT INTO bom_items(project_id,parent_part_id,child_name,quantity,unit,notes,created_at)
               VALUES(?,?,?,?,?,?,?)""",
            (project_id, None, name, qty,
             (row.get(unit_col) or "piece").strip() or "piece",
             (row.get(notes_col) or "").strip() if notes_col else "", _now()))
        count += 1
    con.commit()
    return {"rows_importees": count, "source": p.name}


def _op(op, con, project_id, args, steps, params):
    import app as appmod

    if op == "cad":
        return appmod.perform_cad_generation(project_id, args["template"], args["part_name"],
                                            args.get("params") or {})
    if op == "simulation":
        return appmod.create_simulation(
            project_id, int(args["document_id"]),
            force_N=float(args.get("force_N", 1000.0)),
            youngs_mpa=float(args.get("youngs_mpa", 200000.0)),
            poisson=float(args.get("poisson", 0.3)),
            mesh_size_mm=args.get("mesh_size_mm"))
    if op == "cfd":
        return appmod.create_cfd(
            project_id, name=args.get("name"),
            size_mm=float(args.get("size_mm", 100.0)),
            cells_per_side=int(args.get("cells_per_side", 20)),
            end_time_s=float(args.get("end_time_s", 0.5)),
            lid_speed_m_s=float(args.get("lid_speed_m_s", 1.0)),
            nu_m2_s=float(args.get("nu_m2_s", 1e-4)))
    if op == "package":
        return _package(con, project_id)
    if op == "bom_export":
        return _bom_export(con, project_id)
    if op == "bom_import":
        return _bom_import(con, project_id, args["csv_path"])
    if op == "change_request":
        return create_change_request(con, project_id, ChangeRequestIn(**args))
    if op == "revision":
        part_id = int(args["part_id"])
        status = args.get("status", "brouillon")
        notes = args.get("notes", "")
        cur = con.execute(
            """INSERT INTO revisions(part_id,revision_no,status,document_id,notes,created_at)
               SELECT ?, COALESCE(MAX(revision_no),0)+1, ?, ?, ?, ?
               FROM revisions WHERE part_id=?""",
            (part_id, status, args.get("document_id"), notes, _now(), part_id))
        if cur.rowcount == 0:
            raise HTTPException(422, "Piece introuvable")
        con.commit()
        return {"revision_id": cur.lastrowid}
    if op == "log":
        return {"message": args.get("message", "")}
    raise HTTPException(422, f"Operation de macro inconnue: {op}")


def _jsonable(result):
    """Normalise les retour d'ops (JSONResponse, objets) pour le journal JSON."""
    if hasattr(result, "body"):
        try:
            return json.loads(result.body)
        except Exception:
            return {"raw": str(getattr(result, "body", ""))[:2000]}
    if isinstance(result, (dict, list, str, int, float, bool)) or result is None:
        return result
    return {"result": str(result)}


def execute_macro(con, project_id, name, params=None, macros=None):
    macros = macros if macros is not None else load_macros()
    if name not in macros:
        raise HTTPException(404, f"Macro inconnue: {name}")
    macro = macros[name]
    merged = {**(macro.get("defaults") or {}), **(params or {})}
    started = _now()
    steps = []
    status, error = "ok", ""
    try:
        for st in macro["steps"]:
            sid = str(st.get("id") or f"step{len(steps) + 1}")
            args = _resolve(st.get("params") or {}, steps, merged)
            result = _jsonable(_op(st["op"], con, project_id, args, steps, merged))
            steps.append({"id": sid, "op": st["op"], "ok": True, "result": result})
    except Exception as e:
        status, error = "echec", str(e)[:2000]
        steps.append({"id": f"step{len(steps) + 1}", "op": st.get("op"), "ok": False, "error": error})
    cur = con.execute(
        """INSERT INTO macro_runs(project_id,macro,params_json,status,started_at,finished_at,steps_json,error)
           VALUES(?,?,?,?,?,?,?,?)""",
        (project_id, name, json.dumps(params or {}), status, started, _now(),
         json.dumps(steps, ensure_ascii=False), error))
    con.commit()
    return {"run_id": cur.lastrowid, "macro": name, "status": status, "error": error,
            "started_at": started, "finished_at": _now(), "steps": steps}


# ------------------------------------------------------------------ routes
class ChangeRequestBody(BaseModel):
    reference: str
    title: str
    description: str = ""
    part_id: int
    base_revision: int | None = None
    justification: str = ""


class MacroRunIn(BaseModel):
    name: str
    project_id: int
    params: dict = {}


def register_routes(app):
    @app.get("/api/macros")
    def list_macros():
        macros = load_macros()
        return {"macros": {name: {"description": m["description"],
                                 "steps": [s.get("op") for s in m["steps"]]}
                           for name, m in macros.items()}}

    @app.post("/api/macros/run")
    def run_macro(body: MacroRunIn):
        con = get_db_local()
        try:
            ensure_extension(con)
            project = con.execute("SELECT id FROM projects WHERE id=?", (body.project_id,)).fetchone()
            if not project:
                raise HTTPException(404, "Projet introuvable")
            return execute_macro(con, body.project_id, body.name, body.params)
        finally:
            con.close()

    @app.get("/api/macros/runs")
    def list_macro_runs(project_id: int = Query(...), limit: int = Query(20, ge=1, le=200)):
        con = get_db_local()
        try:
            ensure_extension(con)
            rows = con.execute(
                """SELECT id, project_id, macro, status, started_at, finished_at, error
                   FROM macro_runs WHERE project_id=? ORDER BY id DESC LIMIT ?""",
                (project_id, limit)).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    @app.get("/api/projects/{project_id}/bom/explosion")
    def bom_explosion(project_id: int, root_part_id: int | None = None):
        con = get_db_local()
        try:
            ensure_extension(con)
            nodes = bom_tree(con, project_id, root_part_id)
            return {"project_id": project_id, "root_part_id": root_part_id,
                    "nodes": nodes, "count": len(nodes)}
        finally:
            con.close()

    @app.get("/api/projects/{project_id}/bom/export")
    def bom_export(project_id: int, root_part_id: int | None = None):
        con = get_db_local()
        try:
            ensure_extension(con)
            text, _ = bom_export_csv(con, project_id, root_part_id)
        finally:
            con.close()
        return Response(text, media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="bom_projet_{project_id}.csv"'})

    @app.get("/api/parts/{part_id}/where-used")
    def part_where_used(part_id: int):
        con = get_db_local()
        try:
            ensure_extension(con)
            return where_used(con, part_id)
        finally:
            con.close()

    @app.get("/api/parts/{part_id}/revisions/{revision_no}/diff")
    def revision_diff_endpoint(part_id: int, revision_no: int, target: int | None = None):
        con = get_db_local()
        try:
            ensure_extension(con)
            return revision_diff(con, part_id, revision_no, target)
        finally:
            con.close()

    @app.post("/api/projects/{project_id}/change_requests")
    def create_cr(project_id: int, body: ChangeRequestBody):
        con = get_db_local()
        try:
            ensure_extension(con)
            return create_change_request(con, project_id, body)
        finally:
            con.close()

    @app.get("/api/projects/{project_id}/change_requests")
    def list_cr(project_id: int):
        con = get_db_local()
        try:
            ensure_extension(con)
            rows = con.execute(
                """SELECT cr.*, p.name AS part_name FROM change_requests cr
                   LEFT JOIN parts p ON p.id = cr.part_id
                   WHERE cr.project_id=? ORDER BY cr.id DESC""", (project_id,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    @app.post("/api/change_requests/{cr_id}/approve")
    def approve_cr(cr_id: int, body: DecideIn):
        con = get_db_local()
        try:
            ensure_extension(con)
            return approve_change_request(con, cr_id, body.approver, body.reason)
        finally:
            con.close()

    @app.post("/api/change_requests/{cr_id}/reject")
    def reject_cr(cr_id: int, body: DecideIn):
        con = get_db_local()
        try:
            ensure_extension(con)
            return reject_change_request(con, cr_id, body.approver, body.reason)
        finally:
            con.close()

    @app.get("/api/documents/{document_id}/schema")
    def document_schema(document_id: int):
        con = get_db_local()
        try:
            ensure_extension(con)
            d = con.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
            if not d:
                raise HTTPException(404, "Document introuvable")
            p = Path(d["storage_path"])
            if not p.is_absolute():
                import app as appmod

                p = appmod.ROOT / p
            info = inspect_document_schema(str(p))
            info["document_id"] = document_id
            return info
        finally:
            con.close()


def get_db_local():
    import app as appmod

    return appmod.get_db()


def ensure_platform_extension(con):
    ensure_extension(con)


def stats_extra(con):
    """Compteurs additionnels pour /api/stats (tables peuvent ne pas exister)."""
    out = {}
    for table, key in (("change_requests", "change_requests"), ("macro_runs", "macro_runs")):
        try:
            out[key] = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        except Exception:
            out[key] = 0
    return out
