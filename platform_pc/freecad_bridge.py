"""Pont FreeCAD : dessine une esquisse rectangle via freecadcmd puis ouvre le document.

FreeCAD reste un outil hote optionnel : le hub le detecte, mais ne l'installe pas.
Aucune entree utilisateur n'est executee : seul un script genere ici est lance.
"""
import os
import re
import subprocess
import time
from pathlib import Path

from fastapi import HTTPException
from pydantic import BaseModel

import hub_launcher


def gui_exe():
    return hub_launcher._freecad_exe()


def cmd_exe():
    gui = gui_exe()
    if not gui:
        return None
    for name in ("freecadcmd.exe", "FreeCADCmd.exe"):
        candidate = gui.with_name(name)
        if candidate.exists():
            return candidate
    return None


def rectangle_script(length, width, save_path="rectangle.FCStd"):
    return f'''import FreeCAD as App
import Part

doc = App.newDocument("Rectangle")
sketch = doc.addObject("Sketcher::SketchObject", "Rectangle")
L = {float(length)}
W = {float(width)}
sketch.addGeometry(Part.LineSegment(App.Vector(0, 0, 0), App.Vector(L, 0, 0)), False)
sketch.addGeometry(Part.LineSegment(App.Vector(L, 0, 0), App.Vector(L, W, 0)), False)
sketch.addGeometry(Part.LineSegment(App.Vector(L, W, 0), App.Vector(0, W, 0)), False)
sketch.addGeometry(Part.LineSegment(App.Vector(0, W, 0), App.Vector(0, 0, 0)), False)
doc.recompute()
doc.saveAs({save_path!r})
'''


def _run_script(cmd, script_path):
    proc = subprocess.run([str(cmd), str(script_path)], capture_output=True,
                          text=True, timeout=180)
    doc = Path(script_path).with_suffix(".FCStd")
    if not doc.exists():
        tail = (proc.stderr or proc.stdout or "").strip()[-800:]
        raise HTTPException(500, f"FreeCAD n'a pas produit de document: {tail}")
    return doc


def open_document(path):
    gui = gui_exe()
    if not gui:
        raise HTTPException(409, "FreeCAD absent: installer FreeCAD pour ouvrir le document")
    try:
        proc = subprocess.Popen([str(gui), str(path)], close_fds=True)
    except OSError as exc:
        raise HTTPException(500, f"Echec du lancement de FreeCAD: {exc}")
    return {"pid": proc.pid}


def _safe_name(name):
    cleaned = re.sub(r"[^\w.-]+", "_", (name or "").strip())[:40].strip("._")
    return cleaned or "rectangle"


class DrawIn(BaseModel):
    name: str = ""
    length: float = 80.0
    width: float = 40.0
    open: bool = True


class OpenIn(BaseModel):
    document: str


def register_routes(app):
    @app.get("/api/freecad/info")
    def freecad_info():
        gui, cmd = gui_exe(), cmd_exe()
        return {"available": bool(gui and cmd),
                "gui": str(gui) if gui else None,
                "cmd": str(cmd) if cmd else None}

    @app.post("/api/freecad/draw")
    def freecad_draw(body: DrawIn):
        cmd = cmd_exe()
        if not cmd:
            raise HTTPException(409, "FreeCAD absent: installer FreeCAD (freecadcmd introuvable)")
        for value in (body.length, body.width):
            if not (0 < value <= 100000):
                raise HTTPException(422, "dimensions invalides (0 < valeur <= 100000 mm)")
        import app as appmod
        out_dir = appmod.STORAGE / "freecad"
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = f"{_safe_name(body.name)}_{time.strftime('%Y%m%d_%H%M%S')}"
        script_path = out_dir / f"{stem}.py"
        script_path.write_text(
            rectangle_script(body.length, body.width,
                             str(script_path.with_suffix(".FCStd"))),
            encoding="utf-8")
        try:
            doc = _run_script(cmd, script_path)
        finally:
            script_path.unlink(missing_ok=True)
        opened = False
        if body.open:
            open_document(doc)
            opened = True
        return {"document": str(doc), "name": doc.stem,
                "length": body.length, "width": body.width, "opened": opened}

    @app.post("/api/freecad/open")
    def freecad_open(body: OpenIn):
        import app as appmod
        root = (appmod.STORAGE / "freecad").resolve()
        path = Path(body.document).resolve()
        if not path.is_relative_to(root) or path.suffix.lower() != ".fcstd":
            raise HTTPException(400, "Document hors du dossier FreeCAD du hub")
        if not path.exists():
            raise HTTPException(404, "Document introuvable")
        info = open_document(path)
        return {"document": str(path), **info}
