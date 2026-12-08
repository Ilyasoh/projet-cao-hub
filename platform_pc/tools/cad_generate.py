"""
Worker CAD isole (Phase 2/5) - Projet CAO
Lance par app.py dans un sous-processus separe avec timeout :
un crash OCCT ici ne tue jamais le serveur web.

Usage:  python cad_generate.py --request req.json
req.json: {"template": "plaque|support|arbre|boitier", "params": {...},
           "output_dir": "...", "name": "plaque_test"}
Sortie stdout: derniere ligne "RESULT_JSON=<json>" avec fichiers + geometrie validee.
"""
import argparse
import hashlib
import json
import math
import sys
from pathlib import Path


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_template(template: str, params: dict):
    """Mode algebrique build123d (volumes exacts verifies sur la sonde Phase 2)."""
    from build123d import Box, Cylinder, Pos, Rot

    t = template.lower()
    if t == "plaque":
        L = float(params.get("length", 80)); W = float(params.get("width", 40))
        T = float(params.get("thickness", 5)); hd = float(params.get("hole_d", 6))
        holes = int(params.get("holes", 2)); off = float(params.get("hole_offset", 12))
        solid = Box(L, W, T)
        pts = []
        if holes == 2:
            pts = [(-(L/2-off), 0), (L/2-off, 0)]
        elif holes == 4:
            oy = float(params.get("hole_offset_y", 10))
            pts = [(-(L/2-off), -(W/2-oy)), (L/2-off, -(W/2-oy)),
                   (-(L/2-off), W/2-oy), (L/2-off, W/2-oy)]
        elif holes == 1:
            pts = [(0, 0)]
        for (x, y) in pts:
            solid = solid - Pos(x, y, 0) * Cylinder(hd/2, T*4)
        meta = {"expected_volume_mm3": L*W*T - len(pts)*math.pi*(hd/2)**2*T}
        return solid, meta

    if t == "support":
        L = float(params.get("length", 80)); W = float(params.get("width", 40))
        H = float(params.get("height", 50)); th = float(params.get("thickness", 5))
        hd = float(params.get("hole_d", 6)); holes = int(params.get("holes", 2))
        base = Box(L, W, th)
        wall = Pos(0, -(W/2-th/2), (H-th)/2) * Box(L, th, H-th)
        solid = base + wall
        pts = [(-(L/2-12), 0), (L/2-12, 0)] if holes == 2 else [(0, 0)]
        for (x, y) in pts:
            solid = solid - Pos(x, y, 0) * Cylinder(hd/2, th*4)
        # volume theorique: base + mur - recouvrement (mur demarre a z=0, base centrée: overlap th/2) - trous
        meta = {"expected_volume_mm3": L*W*th + L*th*(H-th) - L*th*(th/2) - len(pts)*math.pi*(hd/2)**2*th}
        return solid, meta

    if t == "arbre":
        d = float(params.get("diameter", 20)); L = float(params.get("length", 100))
        sd = float(params.get("shoulder_d", 30)); sl = float(params.get("shoulder_l", 20))
        # axe le long de X : Pos (translation) applique EN DERNIER apres la rotation
        shaft = Pos(0, 0, 0) * Rot(0, 90, 0) * Cylinder(d/2, L)
        shoulder = Pos(-(L/2)+sl/2, 0, 0) * Rot(0, 90, 0) * Cylinder(sd/2, sl)
        solid = shaft + shoulder
        return solid, {"expected_volume_mm3": math.pi*(d/2)**2*L + math.pi*((sd/2)**2-(d/2)**2)*sl}

    if t == "boitier":
        L = float(params.get("length", 100)); W = float(params.get("width", 70))
        H = float(params.get("height", 40)); wall = float(params.get("wall", 3))
        outer = Box(L, W, H)
        # cavite: du fond interieur (-H/2+wall) jusqu'au-dessus du haut (boitier ouvert)
        cav_bottom = -H/2 + wall
        cav_top = H/2 + 10
        cav_h = cav_top - cav_bottom
        cavity = Pos(0, 0, (cav_bottom + cav_top) / 2) * Box(L-2*wall, W-2*wall, cav_h)
        solid = outer - cavity  # ouvert en haut, fond=wall
        vol = L*W*H - (L-2*wall)*(W-2*wall)*(H-wall)
        return solid, {"expected_volume_mm3": vol}

    raise ValueError(f"Template inconnu: {template} (plaque|support|arbre|boitier)")


def export_dxf_top(solid, path: Path):
    """DXF de la face superieure (contours echantillonnes) - plan 2D de base Phase 7."""
    import ezdxf
    from build123d import Axis

    bb = solid.bounding_box()
    top_z = bb.max.Z
    doc = ezdxf.new(setup=True)
    msp = doc.modelspace()
    faces = solid.faces().filter_by(Axis.Z)
    n_edges = 0
    for f in faces:
        if abs(f.center().Z - top_z) > 1e-6:
            continue
        for e in f.edges():
            pts = []
            for i in range(25):
                p = e @ (i / 24.0)
                pts.append((round(p.X, 4), round(p.Y, 4)))
            if len(pts) >= 2:
                msp.add_lwpolyline(pts)
                n_edges += 1
    doc.saveas(str(path))
    return n_edges


def build_assembly(req: dict):
    """Assemblage Phase 6: importe les pieces STEP/STL, applique pos/rot,
    vue eclatee optionnelle, detection d'interferences par boites englobantes."""
    import math as _math

    from build123d import Compound, Pos, Rot, import_step, import_stl

    items = req.get("items", [])
    explode = float(req.get("explode", 0.0))
    solids = []
    names = []
    centers = []
    for it in items:
        path = Path(it["file"])
        if not path.exists():
            raise ValueError(f"Piece introuvable: {path}")
        if path.suffix.lower() in (".step", ".stp"):
            shape = import_step(str(path))
        else:
            shape = import_stl(str(path))
        pos = [float(v) for v in (it.get("pos") or [0, 0, 0])][:3]
        rot = [float(v) for v in (it.get("rot") or [0, 0, 0])][:3]
        placed = Pos(*pos) * Rot(*rot) * shape
        solids.append(placed)
        names.append(it.get("name", path.stem))
        c = placed.center()
        centers.append((float(c.X), float(c.Y), float(c.Z)))
    if not solids:
        raise ValueError("Assemblage vide")
    # centroid pour l'eclatement
    n = len(centers)
    centroid = [sum(c[i] for c in centers) / n for i in range(3)]
    if explode:
        moved = []
        for idx, (s, c) in enumerate(zip(solids, centers)):
            d = [c[i] - centroid[i] for i in range(3)]
            norm = _math.sqrt(sum(v * v for v in d))
            if norm < 1e-9:
                d = [1.0 if idx == 0 else float(idx), 0.0, 0.0]
                norm = _math.sqrt(sum(v * v for v in d)) or 1.0
            diag = float(s.bounding_box().diagonal_length) if hasattr(s.bounding_box(), "diagonal_length") else 50.0
            off = [d[i] / norm * explode * diag * 0.5 for i in range(3)]
            moved.append(Pos(*off) * s)
        solids = moved
    compound = Compound(children=solids) if len(solids) > 1 else solids[0]
    # interferences simples: recouvrement des boites englobantes entre pieces
    boxes = []
    for s in solids:
        bb = s.bounding_box()
        boxes.append((tuple(bb.min), tuple(bb.max)))
    interferences = []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            lo = [max(boxes[i][0][k], boxes[j][0][k]) for k in range(3)]
            hi = [min(boxes[i][1][k], boxes[j][1][k]) for k in range(3)]
            if all(hi[k] > lo[k] for k in range(3)):
                vol = 1.0
                for k in range(3):
                    vol *= hi[k] - lo[k]
                interferences.append({"a": names[i], "b": names[j],
                                      "bbox_overlap_mm3": round(float(vol), 2),
                                      "note": "approximation par boites englobantes"})
    total_vol = float(sum(float(s.volume) for s in solids))
    meta = {"expected_volume_mm3": total_vol, "interferences": interferences,
            "items": names, "explode": explode}
    return compound, meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", required=True)
    args = ap.parse_args()
    req = json.loads(Path(args.request).read_text(encoding="utf-8"))
    template = req.get("template", "plaque")
    params = req.get("params", {})
    out_dir = Path(req.get("output_dir", "."))
    name = req.get("name") or template
    out_dir.mkdir(parents=True, exist_ok=True)
    warnings = []

    from build123d import export_gltf, export_step, export_stl

    if req.get("mode") == "assembly":
        template = "assembly"
        solid, meta = build_assembly(req)
    else:
        solid, meta = build_template(template, params)

    # STEP: build123d reinitialise les statiques OCCT vers AP214IS (Init_s interne).
    # Le schema reel est relu dans l'en-tete du fichier produit plus bas.
    step_schema = "a_verifier"

    bb = solid.bounding_box()
    _iv = solid.is_valid
    is_valid = _iv() if callable(_iv) else bool(_iv)
    geom = {
        "volume_mm3": round(float(solid.volume), 3),
        "bbox_min": [round(float(v), 3) for v in bb.min],
        "bbox_max": [round(float(v), 3) for v in bb.max],
        "size_mm": [round(float(v), 3) for v in bb.size],
        "is_valid": bool(is_valid),
        "faces": len(solid.faces()),
        "expected_volume_mm3": round(float(meta.get("expected_volume_mm3", 0)), 3),
        "step_schema": step_schema,
        "interferences": meta.get("interferences", []),
        "assembly_items": meta.get("items", []),
    }
    if meta.get("expected_volume_mm3"):
        ec = abs(geom["volume_mm3"] - geom["expected_volume_mm3"]) / max(geom["expected_volume_mm3"], 1e-9) * 100
        geom["volume_error_pct"] = round(ec, 4)
        if ec > 0.5:
            warnings.append(f"Ecart volume {ec:.2f}% vs theorique")
    if not is_valid:
        warnings.append("Solide OCCT declare invalide")

    files = []
    step_path = out_dir / f"{name}.step"
    export_step(solid, str(step_path))
    files.append({"path": str(step_path), "kind": "STEP",
                  "sha256": sha256_file(step_path), "size_bytes": step_path.stat().st_size})
    # verification du schema reel dans l'en-tete FILE_SCHEMA du fichier produit
    import re

    head = step_path.read_bytes()[:4000].decode("utf-8", errors="ignore")
    m = re.search(r"FILE_SCHEMA\(\('([^']+)'\)\)", head)
    schema_reel = m.group(1) if m else "inconnu"
    geom["step_schema"] = schema_reel
    if "242" not in schema_reel:
        warnings.append(
            f"STEP en {schema_reel} : AP242 non obtenu via build123d 0.14 "
            "(son export reinitialise le schema OCCT en AP214IS). AP214IS reste "
            "un format neutre standard, compatible CATIA et la plupart des CAO."
        )

    stl_path = out_dir / f"{name}.stl"
    export_stl(solid, str(stl_path))
    files.append({"path": str(stl_path), "kind": "STL",
                  "sha256": sha256_file(stl_path), "size_bytes": stl_path.stat().st_size})

    try:
        gltf_path = out_dir / f"{name}.glb"
        export_gltf(solid, str(gltf_path), binary=True)
        files.append({"path": str(gltf_path), "kind": "GLB",
                      "sha256": sha256_file(gltf_path), "size_bytes": gltf_path.stat().st_size})
    except Exception as e:
        warnings.append(f"Export glTF echoue: {e}")

    try:
        dxf_path = out_dir / f"{name}.dxf"
        n = export_dxf_top(solid, dxf_path)
        geom["dxf_top_edges"] = n
        files.append({"path": str(dxf_path), "kind": "DXF",
                      "sha256": sha256_file(dxf_path), "size_bytes": dxf_path.stat().st_size})
    except Exception as e:
        warnings.append(f"Export DXF echoue: {e}")

    result = {"template": template, "name": name, "geometry": geom,
              "files": files, "warnings": warnings}
    print("RESULT_JSON=" + json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
