#!/usr/bin/env python3
"""Worker CFD OpenFOAM (isole) : cavite entrainnee (lid-driven cavity, icoFoam).

Genere un cas OpenFOAM minimal (blockMesh + icoFoam), lance blockMesh/icoFoam via
micromamba (env ~/.venvs/cfd-env), lit le temps final atteint et la norme max de U.
Conditions : cavite cubique, paroi superieure mobile (lid), parois fixes (autres faces),
incompressible Newtonian, parametres size_mm / cells_per_side / end_time_s /
lid_speed_m_s / nu_m2_s. Sortie : RESULT_JSON=<json> en derniere ligne.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

CONTROL = """FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      controlDict;
}}
application     icoFoam;
startFrom       startTime;
startTime       0;
stopAt          endTime;
endTime         {end_time};
deltaT          {dt};
writeControl    timeStep;
writeInterval   {write_interval};
purgeWrite      0;
writeFormat     ascii;
writePrecision  6;
runTimeModifiable true;
"""

FV_SCHEMES = """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "system";
    object      fvSchemes;
}
ddtSchemes
{
    default         Euler;
}
gradSchemes
{
    default         Gauss linear;
}
divSchemes
{
    default         none;
    div(phi,U)      Gauss linearUpwind grad(U);
    div(phi)        Gauss linearUpwind grad(U);
}
laplacianSchemes
{
    default         Gauss linear corrected;
}
interpolationSchemes
{
    default         linear;
}
snGradSchemes
{
    default         corrected;
}
"""

FV_SOLUTION = """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "system";
    object      fvSolution;
}
solvers
{
    p
    {
        solver          GAMG;
        tolerance       1e-06;
        relTol          0.05;
        smoother        GaussSeidel;
    }
    pFinal
    {
        solver          GAMG;
        tolerance       1e-06;
        relTol          0.05;
        smoother        GaussSeidel;
    }
    U
    {
        solver          smoothSolver;
        smoother        symGaussSeidel;
        tolerance       1e-05;
        relTol          0;
    }
}
PISO
{
    nCorrectors     2;
    nNonOrthogonalCorrectors 0;
    pRefCell      0;
    pRefValue     0;
}
relaxationFactors
{
    fields
    {
        p       0.3;
    }
    equations
    {
        U       0.7;
    }
}
"""

TRANSPORT = """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "constant";
    object      transportProperties;
}
transportModel  Newtonian;
nu              NU_M2S;
"""

U_FILE = """FoamFile
{
    version     2.0;
    format      ascii;
    class       volVectorField;
    location    "0";
    object      U;
}
dimensions      [0 1 -1 0 0 0 0];
internalField   uniform (0 0 0);
boundaryField
{
    movingWall
    {
        type            movingWallVelocity;
        value           uniform (LID 0 0);
    }
    fixedWalls
    {
        type            noSlip;
    }
}
"""

P_FILE = """FoamFile
{
    version     2.0;
    format      ascii;
    class       volScalarField;
    location    "0";
    object      p;
}
dimensions      [0 2 -2 0 0 0 0];
internalField   uniform 0;
boundaryField
{
    movingWall
    {
        type            zeroGradient;
    }
    fixedWalls
    {
        type            zeroGradient;
    }
}
"""


def blockmesh(size_m: float, n: int) -> str:
    """Cage cubique 0..size, 8 sommets, plaque mobile en z=size (x)."""
    s = size_m
    return f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      blockMeshDict;
}}
convertToMeters 1;
vertices
(
    (0 0 0)
    ({s} 0 0)
    ({s} {s} 0)
    (0 {s} 0)
    (0 0 {s})
    ({s} 0 {s})
    ({s} {s} {s})
    (0 {s} {s})
);
blocks
(
    hex (0 1 2 3 4 5 6 7) ({n} {n} 1) simpleGrading (1 1 1)
);
edges
(
);
boundary
(
    movingWall
    {{
        type        wall;
        faces
        (
            (4 5 6 7)
        );
    }}
    fixedWalls
    {{
        type        wall;
        faces
        (
            (0 1 2 3)
            (1 2 6 5)
            (2 3 7 6)
            (3 0 4 7)
            (0 1 5 4)
        );
    }}
);
mergePatchPairs
(
);
"""


def find_micromamba() -> str:
    for cand in (os.environ.get("CFD_MICROMAMBA"), shutil.which("micromamba"),
                 str(Path.home() / ".hermes/cache/scratch/micromamba")):
        if cand and Path(cand).exists():
            return cand
    return "micromamba"


def run_of_bin(prefix: Path, prog: str, cwd: Path, timeout: int):
    mm = find_micromamba()
    if mm == "micromamba" and not shutil.which(mm):
        return None, "micromamba introuvable"
    p = subprocess.run([mm, "run", "-p", str(prefix), prog], cwd=str(cwd),
                       capture_output=True, text=True, timeout=timeout)
    return p, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", required=True)
    args = ap.parse_args()
    req = json.loads(Path(args.request).read_text(encoding="utf-8"))
    out = Path(req.get("output_dir", "."))
    case = out / req.get("name", "cfd_case")
    params = req.get("params") or {}
    size_mm = float(params.get("size_mm", 100.0))
    n_cells = int(params.get("cells_per_side", 20))
    end_time = float(params.get("end_time_s", 0.5))
    lid = float(params.get("lid_speed_m_s", 1.0))
    nu = float(params.get("nu_m2_s", 1e-4))
    prefix = Path(req.get("env_prefix") or str(Path.home() / ".venvs/cfd-env"))
    t0 = time.time()
    result = {"ok": False, "case_dir": str(case), "warnings": []}
    (case / "system").mkdir(parents=True, exist_ok=True)
    (case / "0").mkdir(parents=True, exist_ok=True)
    (case / "constant").mkdir(parents=True, exist_ok=True)
    dt = min(0.005, end_time / 20.0) if end_time > 0 else 0.005
    write_interval = max(1, int(round(end_time / dt))) if dt > 0 else 1
    (case / "system" / "controlDict").write_text(CONTROL.format(end_time=end_time, dt=dt, write_interval=write_interval))
    (case / "system" / "fvSchemes").write_text(FV_SCHEMES)
    (case / "system" / "fvSolution").write_text(FV_SOLUTION)
    (case / "constant" / "transportProperties").write_text(TRANSPORT.replace("NU_M2S", f"{nu:g}"))
    (case / "system" / "blockMeshDict").write_text(blockmesh(size_mm / 1000.0, n_cells))
    (case / "0" / "U").write_text(U_FILE.replace("LID", f"{lid:g}"))
    (case / "0" / "p").write_text(P_FILE)
    timeout = int(req.get("timeout_s", 1200))
    try:
        p1, err = run_of_bin(prefix, "blockMesh", case, timeout)
        if err or p1.returncode != 0:
            result.update(error=f"blockMesh echoue: {err or (p1.stderr or '')[-400:]}")
            print("RESULT_JSON=" + json.dumps(result)); return 0
        p2, err = run_of_bin(prefix, "icoFoam", case, timeout)
        if err or p2.returncode != 0:
            result.update(error=f"icoFoam echoue: {err or (p2.stderr or '')[-400:]}")
            print("RESULT_JSON=" + json.dumps(result)); return 0
    except subprocess.TimeoutExpired:
        result.update(error="CFD depasse le delai (worker tue)")
        print("RESULT_JSON=" + json.dumps(result)); return 0
    times = sorted(p for p in case.iterdir() if p.is_dir() and p.name.replace(".", "", 1).isdigit())
    final_t = float(times[-1].name) if times else None
    umax = None
    if times:
        utxt = (times[-1] / "U").read_text(errors="ignore") if (times[-1] / "U").exists() else ""
        triples = re.findall(r"\((-?[\d.eE+-]+)\s+(-?[\d.eE+-]+)\s+(-?[\d.eE+-]+)\)", utxt)
        if triples:
            umax = max((float(a) ** 2 + float(b) ** 2 + float(c) ** 2) ** 0.5 for a, b, c in triples)
    files = [{"path": str(p.relative_to(case)), "size_bytes": p.stat().st_size}
             for p in sorted(case.rglob("*")) if p.is_file()]
    result.update(ok=True, final_time_s=final_t, max_velocity_m_s=umax,
                  cells=n_cells ** 2, duration_s=round(time.time() - t0, 3), files=files)
    print("RESULT_JSON=" + json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
