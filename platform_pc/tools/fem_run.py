"""Worker FEM isole (Phase 8) : STEP -> maillage gmsh -> CalculiX -> resultats FRD.

Lance par app.py en sous-processus separe (comme le worker CAD) pour isoler
les crashs des binaires externes. Entree : JSON --request {step_path, output_dir,
ccx_path, gmsh_path, name, params:{force_N, youngs_mpa, poisson, mesh_size_mm}}.
Sortie : ligne RESULT_JSON=... Stdlib uniquement.
Conditions aux limites (assumees et documentees) : face xmin encastree,
traction repartie sur la face xmax selon +X. Materiau lineaire elastique.
"""
import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import time
from pathlib import Path


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_gmsh_inp(path: Path):
    nodes = {}
    elements = []  # (etype, [node ids])
    skipped = 0
    section = None
    etype = None
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        up = line.upper()
        if up.startswith("*NODE"):
            section = "node"
            continue
        if up.startswith("*ELEMENT"):
            section = "elem"
            m = re.search(r"type\s*=\s*([A-Za-z0-9]+)", line, re.I)
            etype = m.group(1).upper() if m else ""
            continue
        if up.startswith("*"):
            section = None
            continue
        parts = [p.strip() for p in line.split(",") if p.strip() != ""]
        if section == "node" and len(parts) >= 4:
            try:
                nodes[int(parts[0])] = (float(parts[1]), float(parts[2]), float(parts[3]))
            except ValueError:
                pass
        elif section == "elem":
            if etype in ("C3D4", "C3D10", "C3D8", "C3D20"):
                try:
                    conn = [int(x) for x in parts[1:]]
                except ValueError:
                    continue
                elements.append((etype, conn))
            else:
                skipped += 1
    return nodes, elements, skipped


def parse_frd(path: Path):
    """Lit les blocs DISP et STRESS nodaux d'un .frd CalculiX -> maxima."""
    max_disp = 0.0
    max_vm = 0.0
    mode = None
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\n")
            if " -4" in line[:8] or line.startswith(" -4"):
                head = line[3:].strip()
                if head.startswith("DISP"):
                    mode = "disp"
                elif head.startswith("STRESS"):
                    mode = "stress"
                else:
                    mode = None
                continue
            if line.startswith(" -1") and mode:
                vals = line[13:].split()
                try:
                    nums = [float(v) for v in vals]
                except ValueError:
                    continue
                if mode == "disp" and len(nums) >= 3:
                    d = math.sqrt(nums[0] ** 2 + nums[1] ** 2 + nums[2] ** 2)
                    max_disp = max(max_disp, d)
                elif mode == "stress" and len(nums) >= 6:
                    sxx, syy, szz, sxy, syz, szx = nums[:6]
                    vm = math.sqrt(0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2)
                                   + 3.0 * (sxy ** 2 + syz ** 2 + szx ** 2))
                    max_vm = max(max_vm, vm)
            elif line.startswith(" -3"):
                mode = None
    return max_disp, max_vm


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", required=True)
    args = ap.parse_args()
    req = json.loads(Path(args.request).read_text(encoding="utf-8"))
    t0 = time.time()
    step = Path(req["step_path"])
    out = Path(req["output_dir"])
    out.mkdir(parents=True, exist_ok=True)
    name = req.get("name", "fem")
    params = req.get("params", {})
    force_n = float(params.get("force_N", 1000.0))
    young = float(params.get("youngs_mpa", 200000.0))
    poisson = float(params.get("poisson", 0.3))
    mesh_size = params.get("mesh_size_mm")
    warnings = []
    gmsh = req["gmsh_path"]
    ccx = req["ccx_path"]

    raw_inp = out / f"{name}_mesh_raw.inp"
    cmd = [gmsh, "-3", "-format", "inp", "-o", str(raw_inp)]
    if mesh_size:
        cmd += ["-clmax", str(float(mesh_size))]
    cmd.append(str(step))
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if r.returncode != 0 or not raw_inp.exists():
        print("RESULT_JSON=" + json.dumps({"ok": False, "error": "gmsh a echoue",
              "stderr_tail": (r.stderr or r.stdout)[-500:], "warnings": warnings}))
        return 1
    nodes, elements, skipped = parse_gmsh_inp(raw_inp)
    if skipped:
        warnings.append(f"{skipped} elements non volumiques ignores (surfaces gmsh)")
    if not nodes or not elements:
        print("RESULT_JSON=" + json.dumps({"ok": False, "error": "Maillage vide apres filtrage",
              "warnings": warnings}))
        return 1
    if len({e[0] for e in elements}) > 1:
        # Un seul type par bloc *ELEMENT dans le deck : on garde le dominant.
        from collections import Counter

        main_type = Counter(e[0] for e in elements).most_common(1)[0][0]
        n_drop = len(elements) - sum(1 for e in elements if e[0] == main_type)
        elements = [e for e in elements if e[0] == main_type]
        warnings.append(f"Types mixtes: garde {main_type} uniquement ({n_drop} elements retires)")

    xs = [c[0] for c in nodes.values()]
    xmin, xmax = min(xs), max(xs)
    tol = 1e-4 + (float(mesh_size) * 0.01 if mesh_size else 0.0)
    fixed = [nid for nid, c in nodes.items() if abs(c[0] - xmin) <= tol]
    loaded = [nid for nid, c in nodes.items() if abs(c[0] - xmax) <= tol]
    if not fixed or not loaded:
        warnings.append("Faces xmin/xmax non trouvees avec la tolerance choisie")
    per_node = force_n / len(loaded) if loaded else 0.0

    deck = out / f"{name}.inp"
    etype = elements[0][0]
    with open(deck, "w", encoding="utf-8") as f:
        f.write("*HEADING\nProjet CAO - FEM traction x\n")
        f.write("*NODE\n")
        for nid in sorted(nodes):
            x, y, z = nodes[nid]
            f.write(f"{nid}, {x:.6f}, {y:.6f}, {z:.6f}\n")
        f.write(f"*ELEMENT,TYPE={etype},ELSET=SOLID\n")
        for i, (_, conn) in enumerate(elements, start=1):
            f.write(f"{i}, " + ", ".join(str(c) for c in conn) + "\n")
        f.write(f"*MATERIAL,NAME=STEEL\n*ELASTIC\n{young}, {poisson}\n")
        f.write("*SOLID SECTION,ELSET=SOLID,MATERIAL=STEEL\n")
        f.write("*STEP\n*STATIC\n")
        f.write("*BOUNDARY\n")
        for nid in sorted(fixed):
            f.write(f"{nid}, 1, 3, 0.0\n")
        f.write("*CLOAD\n")
        for nid in sorted(loaded):
            f.write(f"{nid}, 1, {per_node:.6f}\n")
        f.write("*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n")

    r = subprocess.run([ccx, name], cwd=out, capture_output=True, text=True, timeout=900)
    frd = out / f"{name}.frd"
    dat = out / f"{name}.dat"
    if r.returncode != 0 or not frd.exists():
        print("RESULT_JSON=" + json.dumps({"ok": False, "error": "CalculiX a echoue",
              "stdout_tail": (r.stdout or "")[-800:], "stderr_tail": (r.stderr or "")[-800:],
              "warnings": warnings}))
        return 1
    max_disp, max_vm = parse_frd(frd)
    files = []
    for kind, p in (("INP", deck), ("FRD", frd), ("DAT", dat), ("MESH_RAW", raw_inp)):
        if p.exists():
            files.append({"kind": kind, "path": str(p), "filename": p.name,
                          "size_bytes": p.stat().st_size, "sha256": sha256_file(p)})
    result = {
        "ok": True, "duration_s": round(time.time() - t0, 2),
        "nodes": len(nodes), "elements": len(elements), "element_type": etype,
        "mesh_size_mm": mesh_size, "force_N": force_n, "youngs_mpa": young, "poisson": poisson,
        "fixed_nodes": len(fixed), "loaded_nodes": len(loaded),
        "max_displacement_mm": round(max_disp, 6), "max_von_mises_mpa": round(max_vm, 6),
        "bbox_x_mm": [round(xmin, 3), round(xmax, 3)],
        "files": files, "warnings": warnings,
    }
    print("RESULT_JSON=" + json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
