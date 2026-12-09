"""Tests PLM avance (explosion BOM, where-used, diff revisions, change requests, macros, schema AP242)."""
import io
import uuid

import pytest


@pytest.fixture
def project_id(client):
    """Projet dedie a ces tests, isole des donnees de demonstration."""
    r = client.post("/api/projects", json={"name": f"__plm_{uuid.uuid4().hex[:8]}"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _part(client, project_id, name, params=None):
    r = client.post(f"/api/projects/{project_id}/parts",
                    json={"name": name, "parameters": params or {}})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _bom(client, project_id, parent, child, qty=1):
    r = client.post(f"/api/projects/{project_id}/bom/items",
                    json={"part_id": parent, "child_name": child, "quantity": qty})
    assert r.status_code == 200, r.text


def test_bom_explosion_niveaux(client, project_id):
    a = _part(client, project_id, "__bom_a")
    b = _part(client, project_id, "__bom_b")
    c = _part(client, project_id, "__bom_c")
    _bom(client, project_id, a, "__bom_b", 2)
    _bom(client, project_id, b, "__bom_c", 3)

    r = client.get(f"/api/projects/{project_id}/bom/explosion")
    assert r.status_code == 200, r.text
    nodes = {n["child_name"]: n for n in r.json()["nodes"]}
    assert nodes["__bom_b"]["level"] == 2 and nodes["__bom_b"]["quantite_totale"] == 2
    assert nodes["__bom_c"]["level"] == 3 and nodes["__bom_c"]["quantite_totale"] == 6
    assert ">" in nodes["__bom_c"]["path"]


def test_bom_export_csv_multi_niveaux(client, project_id):
    a = _part(client, project_id, "__csv_a")
    b = _part(client, project_id, "__csv_b")
    _bom(client, project_id, a, "__csv_b", 2)
    r = client.get(f"/api/projects/{project_id}/bom/export")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    lines = r.text.strip().splitlines()
    assert any("__csv_b" in ln and "2" in ln for ln in lines)


def test_where_used(client, project_id):
    a = _part(client, project_id, "__wu_parent")
    c = _part(client, project_id, "__wu_fils")
    _bom(client, project_id, a, "__wu_fils", 1)
    r = client.get(f"/api/parts/{c}/where-used")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["direct_count"] >= 1
    assert d["bom_parents"][0]["parent_name"] == "__wu_parent"


def test_revision_diff(client, project_id):
    pid = _part(client, project_id, "__diff_piece", {"l": 10, "w": 5})
    r = client.post(f"/api/parts/{pid}/revisions", json={"status": "valide", "notes": "rev2"})
    assert r.status_code == 200

    r = client.get(f"/api/parts/{pid}/revisions/1/diff")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["base"] == 1 and d["target"] == 2 and d["change_count"] >= 2
    fields = {c["field"] for c in d["changes"]}
    assert {"status", "notes"} <= fields


def test_change_request_approve_creates_revision(client, project_id):
    pid = _part(client, project_id, "__cr_piece", {"l": 20})
    r = client.post(f"/api/projects/{project_id}/change_requests", json={
        "reference": "ECO-TEST-1", "title": "Epaisseur",
        "description": "ajustement", "part_id": pid, "base_revision": 1,
        "justification": "client"})
    assert r.status_code == 200, r.text
    cr = r.json()
    assert cr["status"] == "propose"

    r2 = client.post(f"/api/change_requests/{cr['id']}/approve",
                     json={"approver": "Ilyas", "reason": "conforme"})
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert body["status"] == "approuve" and body["new_revision"] == 2
    assert len(client.get(f"/api/parts/{pid}/revisions").json()) == 2

    r3 = client.post(f"/api/projects/{project_id}/change_requests", json={
        "reference": "ECO-TEST-2", "title": "Refus", "part_id": pid})
    r4 = client.post(f"/api/change_requests/{r3.json()['id']}/reject",
                     json={"approver": "Ilyas", "reason": "non concorde"})
    assert r4.status_code == 200 and r4.json()["status"] == "refuse"
    assert len(client.get(f"/api/parts/{pid}/revisions").json()) == 2


def test_macro_dossier_fournisseur(client, project_id):
    r = client.post("/api/macros/run", json={
        "name": "dossier_fournisseur", "project_id": project_id, "params": {}})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "ok", d
    assert len(d["steps"]) == 3

    runs = client.get("/api/macros/runs", params={"project_id": project_id}).json()
    assert runs and runs[0]["macro"] == "dossier_fournisseur" and runs[0]["status"] == "ok"


def test_macro_inconnue_404(client, project_id):
    r = client.post("/api/macros/run", json={"name": "__nope", "project_id": project_id})
    assert r.status_code == 404


def test_macro_reference_resolution():
    import advanced_plm as ap

    steps = [{"id": "cad", "result": {"document_ids": {"STEP": 62}}}]
    assert ap._lookup("cad.document_ids.STEP", steps, {}) == 62
    assert ap._lookup("steps.cad.document_ids.STEP", steps, {}) == 62
    assert ap._lookup("params.force_N", steps, {"force_N": 1000.0}) == 1000.0


def test_macro_jsonable_response():
    import advanced_plm as ap

    class Resp:
        body = b'{"detail": "bloque", "status_code": 202}'

    assert ap._jsonable(Resp()) == {"detail": "bloque", "status_code": 202}
    assert ap._jsonable({"a": 1}) == {"a": 1}
    assert ap._jsonable("texte") == "texte"


def test_document_schema_step_and_ap242(client, project_id):
    content = ("ISO-10303-21;\nHEADER;\nFILE_SCHEMA('AP214IS');\nENDSEC;\n"
               "END-ISO-10303-21;\n").encode()
    r = client.post(f"/api/projects/{project_id}/upload",
                    files={"file": ("t214.step", io.BytesIO(content), "application/octet-stream")})
    assert r.status_code == 200, r.text
    doc_id = r.json()["id"]
    d = client.get(f"/api/documents/{doc_id}/schema").json()
    assert d["schema"] == "AP214IS" and d["is_ap242"] is False

    content2 = content.replace(b"AP214IS", b"AP242DIS")
    r2 = client.post(f"/api/projects/{project_id}/upload",
                     files={"file": ("t242.step", io.BytesIO(content2), "application/octet-stream")})
    assert r2.status_code == 200
    d2 = client.get(f"/api/documents/{r2.json()['id']}/schema").json()
    assert d2["schema"] == "AP242DIS" and d2["is_ap242"] is True
