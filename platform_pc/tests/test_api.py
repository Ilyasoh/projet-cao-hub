"""Tests automatiques API (Phase 1.4) + regressions phases 2/4/6/10/11/13."""
import hashlib
import io
import shutil
import zipfile
from pathlib import Path

import pytest


def test_health_schema_wal(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "ok" and d["repos"] == 141 and d["schema_version"] == 2
    # WAL actif sur la copie de test
    import sqlite3
    import app as appmod
    con = sqlite3.connect(appmod.DB_PATH)
    mode = con.execute("PRAGMA journal_mode").fetchone()[0]
    ver = con.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]
    con.close()
    assert mode.lower() == "wal" and ver == "2"


def test_project_create_and_duplicate(client):
    r = client.post("/api/projects", json={"name": "__test_proj", "description": "t"})
    assert r.status_code == 200
    r2 = client.post("/api/projects", json={"name": "__test_proj"})
    assert r2.status_code == 409


def test_part_revision_flow(client, project_id):
    r = client.post(f"/api/projects/{project_id}/parts",
                    json={"name": "__test_piece", "parameters": {"l": 10}})
    assert r.status_code == 200
    pid = r.json()["id"]
    revs = client.get(f"/api/parts/{pid}/revisions").json()
    assert len(revs) == 1 and revs[0]["revision_no"] == 1
    r2 = client.post(f"/api/parts/{pid}/revisions",
                     json={"status": "valide", "notes": "rev2"})
    assert r2.status_code == 200 and r2.json()["revision_no"] == 2
    part = [p for p in client.get(f"/api/projects/{project_id}/parts").json() if p["id"] == pid][0]
    assert part["revision_no"] == 2 and part["status"] == "valide"
    # historique conserve: les 2 revisions existent toujours
    assert len(client.get(f"/api/parts/{pid}/revisions").json()) == 2


def test_upload_secure_and_hash(client, project_id):
    content = b"ISO-10303-21;\nHEADER;\n"
    r = client.post(f"/api/projects/{project_id}/upload",
                    files={"file": ("piece_test.step", io.BytesIO(content), "application/octet-stream")})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["sha256"] == hashlib.sha256(content).hexdigest()
    assert d["kind"] == "STEP" and d["size_bytes"] == len(content)
    # extension refusee
    r2 = client.post(f"/api/projects/{project_id}/upload",
                     files={"file": ("evil.exe", io.BytesIO(b"MZ"), "application/octet-stream")})
    assert r2.status_code == 422
    # telechargement du document
    f = client.get(f"/api/documents/{d['id']}/file")
    assert f.status_code == 200 and f.content == content


def test_bom_csv(client, project_id):
    r = client.post(f"/api/projects/{project_id}/bom/items",
                    json={"child_name": "Vis M6x20", "quantity": 4, "unit": "piece"})
    assert r.status_code == 200
    csv = client.get(f"/api/projects/{project_id}/bom.csv")
    assert csv.status_code == 200 and "Vis M6x20" in csv.text


def test_search_fts(client):
    r = client.get("/api/search", params={"q": "freecad"})
    assert r.status_code == 200
    names = [x["full_name"] for x in r.json()["repos"]]
    assert "FreeCAD/FreeCAD" in names


def test_dbc_import(client, project_id):
    dbc = (b'VERSION ""\nBS_: 500000\nBU_: ECU1\n\n'
           b'BO_ 256 Moteur: 8 ECU1\n SG_ Regime: 0|16@1+ (0.25,0) "rpm" ECU1\n'
           b' SG_ Temp: 16|8@1- (1,-40) "degC" ECU1\n\n'
           b'BO_ 512 Frein: 4 ECU1\n SG_ Pression: 0|16@1+ (0.1,0) "bar" ECU1\n')
    r = client.post(f"/api/projects/{project_id}/can/import-dbc",
                    files={"file": ("t.dbc", io.BytesIO(dbc), "text/plain")})
    assert r.status_code == 200 and r.json() == {"messages": 2, "signals": 3}
    msgs = client.get(f"/api/projects/{project_id}/can/messages").json()
    moteur = [m for m in msgs if m["name"] == "Moteur"][0]
    assert [s["name"] for s in moteur["signals"]] == ["Regime", "Temp"]
    assert moteur["signals"][0]["factor"] == 0.25


def test_ai_propose_only_no_exec(client, project_id):
    r = client.post(f"/api/projects/{project_id}/ai/propose",
                    json={"prompt": "plaque 100x50x3 avec 2 trous"})
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "propose" and d["template"] == "plaque"
    import json as _json
    params = _json.loads(d["params_json"])
    assert params["length"] == 100.0 and params["width"] == 50.0 and params["thickness"] == 3.0


def test_simulation_degrades_without_ccx(client, project_id, monkeypatch):
    monkeypatch.setenv("PROJET_CAO_NO_FEM", "1")  # force la degradation, ccx ou non present
    up = client.post(f"/api/projects/{project_id}/upload",
                     files={"file": ("sim_piece.step", io.BytesIO(b"ISO-10303-21;"), "application/octet-stream")})
    assert up.status_code == 200
    r = client.post(f"/api/projects/{project_id}/simulations", params={"document_id": up.json()["id"]})
    assert r.status_code == 202
    assert r.json()["status"] == "bloque_dependance"
    # document inexistant: 404 propre, pas d'erreur FK
    r2 = client.post(f"/api/projects/{project_id}/simulations", params={"document_id": 999999})
    assert r2.status_code == 404


@pytest.mark.slow
def test_cad_plaque_end_to_end(client, project_id):
    r = client.post(f"/api/projects/{project_id}/cad/template", json={
        "template": "plaque", "part_name": "__test_plaque",
        "params": {"length": 80, "width": 40, "thickness": 5, "hole_d": 6, "holes": 2}})
    assert r.status_code == 200, r.text
    d = r.json()
    g = d["geometry"]
    assert g["is_valid"] is True
    assert g["volume_error_pct"] == 0.0
    assert g["size_mm"] == [80.0, 40.0, 5.0]
    assert set(d["document_ids"]) == {"STEP", "STL", "GLB", "DXF"}
    # fichiers reels sur disque, non vides, hashes presents en base
    docs = client.get(f"/api/projects/{project_id}/documents").json()
    mine = [x for x in docs if x["filename"].startswith("__test_plaque")]
    assert len(mine) == 4 and all(x["size_bytes"] > 0 and len(x["sha256"]) == 64 for x in mine)
    # revision valide creee automatiquement
    part_id = d["part"]["id"]
    revs = client.get(f"/api/parts/{part_id}/revisions").json()
    assert revs[-1]["status"] == "valide"
    # package fournisseur zip complet
    pkg = client.get(f"/api/projects/{project_id}/export-package")
    assert pkg.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(pkg.content))
    assert "BOM.csv" in z.namelist() and "MANIFEST.txt" in z.namelist()
    assert any(n.endswith(".step") for n in z.namelist())


FAKE_PCB = """(kicad_pcb (version 20240108) (generator "pcbnew")
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (31 "Edge.Cuts" user))
  (gr_line (start 100 80) (end 150 80) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 150 80) (end 150 110) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 150 110) (end 100 110) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 100 110) (end 100 80) (layer "Edge.Cuts") (width 0.1))
  (footprint "Resistor_SMD:R_0603" (layer "F.Cu") (at 110 90)
    (property "Reference" "R1" (at 110 88) (layer "F.SilkS"))
    (property "Value" "10k" (at 110 92) (layer "F.SilkS")))
  (footprint "Resistor_SMD:R_0603" (layer "F.Cu") (at 130 90)
    (property "Reference" "R2" (at 130 88) (layer "F.SilkS"))
    (property "Value" "10k" (at 130 92) (layer "F.SilkS")))
  (footprint "Package_TO_SOT_SMD:SOT-23" (layer "F.Cu") (at 125 100)
    (property "Reference" "Q1" (at 125 98) (layer "F.SilkS"))
    (property "Value" "BC847" (at 125 102) (layer "F.SilkS"))))
"""


def test_ecad_kicad_import(client, project_id):
    r = client.post(f"/api/projects/{project_id}/ecad/import-kicad",
                    files={"file": ("demo.kicad_pcb", FAKE_PCB.encode(), "text/plain")})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["footprint_count"] == 3
    assert d["thickness_mm"] == 1.6
    assert d["board_bbox_mm"]["size_x_mm"] == 50.0
    assert d["board_bbox_mm"]["size_y_mm"] == 30.0
    assert d["bom_lines_created"] == 2
    refs = {f["reference"] for f in d["footprints"]}
    assert refs == {"R1", "R2", "Q1"}
    bom = client.get(f"/api/projects/{project_id}/bom").json()
    ecad_lines = [b for b in bom if b["notes"].startswith("ECAD import")]
    assert len(ecad_lines) == 2
    bad = client.post(f"/api/projects/{project_id}/ecad/import-kicad",
                      files={"file": ("x.txt", b"hi", "text/plain")})
    assert bad.status_code == 422


@pytest.mark.slow
def test_fem_run_end_to_end(client, project_id):
    import app as appmod
    ccx, gmsh = appmod.fem_binaries()
    if not ccx or not gmsh:
        pytest.skip("ccx/gmsh absents sur cette machine")
    r = client.post(f"/api/projects/{project_id}/cad/template", json={
        "template": "plaque", "part_name": "__test_fem",
        "params": {"length": 80, "width": 40, "thickness": 5, "hole_d": 6, "holes": 2}})
    assert r.status_code == 200, r.text
    step_id = r.json()["document_ids"]["STEP"]
    sim = client.post(f"/api/projects/{project_id}/simulations",
                      params={"document_id": step_id, "force_N": 10000, "mesh_size_mm": 4.0})
    assert sim.status_code == 200, sim.text
    d = sim.json()
    assert d["job"]["status"] == "termine"
    res = d["result"]
    assert res["ok"] is True
    assert res["nodes"] > 100 and res["elements"] > 100
    assert res["max_von_mises_mpa"] > 10  # traction 10kN sur 40x5 mm2 = 50 MPa nominaux
    assert res["max_displacement_mm"] > 0.005
    assert "FRD" in d["document_ids"] and "INP" in d["document_ids"]


@pytest.mark.slow
def test_cfd_run_end_to_end(client, project_id):
    import app as appmod
    if not appmod.cfd_binaries():
        pytest.skip("OpenFOAM absent sur cette machine")
    r = client.post(f"/api/projects/{project_id}/cfd/run",
                    params={"name": "__test_cfd", "cells_per_side": 8, "end_time_s": 0.05})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["job"]["status"] == "termine"
    res = d["result"]
    assert res["ok"] is True
    assert res["final_time_s"] == pytest.approx(0.05)
    assert res["max_velocity_m_s"] > 0.5  # le lid pousse le fluide
    assert "case_zip" in d["document_ids"] and "result" in d["document_ids"]


def test_cfd_degrades_without_binaries(client, project_id, monkeypatch):
    import app as appmod
    monkeypatch.setenv("PROJET_CAO_NO_CFD", "1")
    r = client.post(f"/api/projects/{project_id}/cfd/run?cells_per_side=8&end_time_s=0.05")
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "bloque_dependance"
