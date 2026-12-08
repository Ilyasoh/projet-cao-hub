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


def test_simulation_degrades_without_ccx(client, project_id):
    if shutil.which("ccx"):
        pytest.skip("ccx present: chemin different")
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
