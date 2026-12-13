"""Lancement 1-clic des repos (hub) : table, recettes, runner, API."""
import json
import sqlite3
import time
import zipfile
from pathlib import Path

import pytest

import app
import hub_launcher


def test_launch_jobs_table_exists(client):
    con = sqlite3.connect(app.DB_PATH)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(launch_jobs)")]
    finally:
        con.close()
    assert {"id", "repo_id", "action", "status", "pid", "log_path"} <= set(cols)


def test_recipes_exist_in_catalog_with_matching_kind():
    con = sqlite3.connect(app.DB_PATH)
    try:
        rows = {r[0]: r[1] for r in con.execute("SELECT full_name, runnable_kind FROM repos")}
    finally:
        con.close()
    for name, recipe in hub_launcher.RECIPES.items():
        assert name in rows, name
        assert rows[name] == recipe["kind"], name


def test_pinokio_launcher_json_is_valid():
    root = app.BASE / "hub" / "launchers"
    folders = [p for p in root.iterdir() if p.is_dir()]
    assert folders
    for folder in folders:
        for name in ("install.json", "start.json", "update.json"):
            data = json.loads((folder / name).read_text(encoding="utf-8"))
            assert data["run"] and data["run"][0]["method"] == "shell.run"
        assert "module.exports" in (folder / "pinokio.js").read_text(encoding="utf-8")


def test_every_recipe_has_a_launcher():
    for name, recipe in hub_launcher.RECIPES.items():
        if recipe["kind"] == "web":
            continue
        if recipe["kind"] == "cli":
            assert recipe["app"] in hub_launcher.CLI_APPS, name
            continue
        if recipe["kind"] == "mcp":
            assert name in hub_launcher.MCP_APPS, name
            continue
        if recipe["app"] in hub_launcher.PORTABLE_APPS or recipe["app"] == "leocad":
            continue
        if recipe["app"] in hub_launcher.BUILD_APPS:
            continue
        assert (app.BASE / "hub" / "launchers" / recipe["app"]).is_dir(), name


def test_find_model_routes_by_extension(tmp_path):
    (tmp_path / "a.stl").write_text("solid x", encoding="utf-8")
    assert hub_launcher._find_model(tmp_path)[0] == "mayo"
    (tmp_path / "part.scad").write_text("cube(1);", encoding="utf-8")
    assert hub_launcher._find_model(tmp_path)[0] == "openscad"
    other = tmp_path / "other"
    other.mkdir()
    (other / "model.FCStd").write_text("", encoding="utf-8")
    assert hub_launcher._find_model(other)[0] == "freecad"
    empty = tmp_path / "empty"
    empty.mkdir()
    try:
        hub_launcher._find_model(empty)
    except RuntimeError:
        pass
    else:
        raise AssertionError("depot sans modele doit echouer")


def test_launch_any_data_repo_dry_run(client, monkeypatch):
    monkeypatch.setenv("PROJET_CAO_LAUNCH_DRY_RUN", "1")
    rid = _repo_id(client, "JustinSDK/dotSCAD")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded"


def test_launch_resource_repo_dry_run(client, monkeypatch):
    monkeypatch.setenv("PROJET_CAO_LAUNCH_DRY_RUN", "1")
    rid = _repo_id(client, "ad-si/awesome-3d-printing")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded"


def test_launch_printlab_server(client, monkeypatch):
    class FakeProc:
        pid = 4466

    monkeypatch.setattr(hub_launcher, "_ensure_server", lambda app, storage, log: None)
    monkeypatch.setattr(
        hub_launcher, "_launch_server",
        lambda app, storage, log: (FakeProc(), "http://127.0.0.1:9/"),
    )
    rid = _repo_id(client, "AFangTeam/PrintLab")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded", job.get("log_tail")
    assert job["pid"] == 4466
    assert "PrintLab: http://127.0.0.1:9/" in job["message"]


def test_launch_pascal_editor_server(client, monkeypatch):
    class FakeProc:
        pid = 4477

    monkeypatch.setattr(hub_launcher, "_ensure_server", lambda app, storage, log: None)
    monkeypatch.setattr(
        hub_launcher, "_launch_server",
        lambda app, storage, log: (FakeProc(), "http://127.0.0.1:9/"),
    )
    rid = _repo_id(client, "pascalorg/editor")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded", job.get("log_tail")
    assert job["pid"] == 4477
    assert "PascalEditor: http://127.0.0.1:9/" in job["message"]


def _repo_id(client, full_name):
    rows = client.get("/api/repos", params={"limit": 500}).json()
    return next(r["id"] for r in rows if r["full_name"] == full_name)


def _wait_job(client, job_id, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/launch/jobs/{job_id}").json()
        if job["status"] in ("succeeded", "failed", "stopped"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} non termine: {job}")


def test_launch_unknown_repo_404(client):
    assert client.post("/api/repos/999999/launch").status_code == 404


def test_launch_without_recipe_conflict(client):
    rid = _repo_id(client, "f-io/LIVI")
    r = client.post(f"/api/repos/{rid}/launch")
    assert r.status_code == 409
    assert "UAC" in r.json()["detail"]


def test_webapp_route_refuses_non_web_repo(client):
    rid = _repo_id(client, "openscad/openscad")
    assert client.get(f"/webapp/{rid}/index.html").status_code == 404


def test_launch_blocked_reason_by_kind():
    assert "web" in hub_launcher.launch_blocked_reason({"runnable_kind": "web"}).lower()
    assert "ligne de commande" in hub_launcher.launch_blocked_reason({"runnable_kind": "cli"})


def test_mcp_entries_match_catalog():
    con = sqlite3.connect(app.DB_PATH)
    try:
        rows = {r[0]: r[1] for r in con.execute("SELECT full_name, runnable_kind FROM repos")}
    finally:
        con.close()
    for name in hub_launcher.MCP_APPS:
        assert rows[name] == "mcp", name


def test_blocked_repos_not_launchable(client):
    rows = client.get("/api/repos", params={"limit": 500}).json()
    by = {r["full_name"]: r for r in rows}
    for name in hub_launcher._BLOCKED_REPOS:
        assert by[name]["launchable"] is False, name
        r = client.post(f"/api/repos/{by[name]['id']}/launch")
        assert r.status_code == 409, name
        assert r.json()["detail"]


def test_launch_mcp_writes_config(client, monkeypatch):
    monkeypatch.setattr(hub_launcher, "_ensure_mcp", lambda storage, log: None)
    rid = _repo_id(client, "neka-nat/freecad-mcp")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded"
    path = app.STORAGE / "hub" / "mcp" / "neka-nat__freecad-mcp.mcp.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    server = data["mcpServers"]["freecad"]
    assert server["args"] == ["freecad-mcp"]
    assert server["command"]


def test_launch_puran_water_mcp_uses_ezdxf(client, monkeypatch):
    monkeypatch.setattr(hub_launcher, "_ensure_mcp", lambda storage, log: None)
    rid = _repo_id(client, "puran-water/autocad-mcp")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded", job.get("log_tail")
    path = app.STORAGE / "hub" / "mcp" / "puran-water__autocad-mcp.mcp.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    server = data["mcpServers"]["autocad-mcp"]
    assert server["env"]["AUTOCAD_MCP_BACKEND"] == "ezdxf"
    assert server["args"][-2:] == ["-m", "autocad_mcp"]


def test_launch_aieng_mcp_writes_config(client, monkeypatch):
    monkeypatch.setattr(hub_launcher, "_ensure_mcp", lambda storage, log: None)
    rid = _repo_id(client, "armpro24-blip/cad-cae-copilot")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded", job.get("log_tail")
    path = app.STORAGE / "hub" / "mcp" / "armpro24-blip__cad-cae-copilot.mcp.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    server = data["mcpServers"]["aieng"]
    assert server["args"][-1] == "aieng-workbench-mcp"
    assert "--with" in server["args"]
    assert server["command"]


def test_launch_fornjot_builds_and_runs(client, monkeypatch):
    class FakeProc:
        pid = 4699

    monkeypatch.setattr(
        hub_launcher, "_ensure_build_app",
        lambda app, log, storage: Path("C:/fake/fj.exe"),
    )
    monkeypatch.setattr(hub_launcher.subprocess, "Popen", lambda *a, **k: FakeProc())
    rid = _repo_id(client, "hannobraun/fornjot")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded", job.get("log_tail")
    assert job["pid"] == 4699
    assert "fornjot lance" in job["message"]


def test_launch_opengeometry_node_repl(client, monkeypatch):
    class FakeProc:
        pid = 4251

    monkeypatch.setattr(hub_launcher, "_ensure_node_lib", lambda app, storage, log: None)
    monkeypatch.setattr(
        hub_launcher, "_launch_node_lib", lambda app, storage, log: FakeProc()
    )
    rid = _repo_id(client, "OpenGeometry-io/OpenGeometry")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded", job.get("log_tail")
    assert job["pid"] == 4251
    assert "Terminal Node" in job["message"]


def test_launch_plugin_installs_addon(client, monkeypatch):
    installed = {}

    def fake_install(repo, log_path):
        installed["repo"] = repo["full_name"]
        return Path("C:/fake/Mod") / hub_launcher.FREECAD_ADDONS[repo["full_name"]]

    monkeypatch.setattr(hub_launcher, "install_freecad_addon", fake_install)
    rid = _repo_id(client, "realthunder/FreeCAD_assembly3")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded", job.get("log_tail")
    assert installed["repo"] == "realthunder/FreeCAD_assembly3"
    assert "Addon FreeCAD" in job["message"]


def test_launch_lib_opens_repl(client, monkeypatch):
    class FakeProc:
        pid = 4242

    monkeypatch.setattr(hub_launcher, "_ensure_lib", lambda app, storage, log: None)
    monkeypatch.setattr(
        hub_launcher, "_launch_lib", lambda app, storage, log: FakeProc()
    )
    rid = _repo_id(client, "heitzmann/gdspy")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded", job.get("log_tail")
    assert job["pid"] == 4242
    assert "Terminal Python" in job["message"]


def test_launch_sand3d_repl(client, monkeypatch):
    class FakeProc:
        pid = 4243

    monkeypatch.setattr(hub_launcher, "_ensure_lib", lambda app, storage, log: None)
    monkeypatch.setattr(
        hub_launcher, "_launch_lib", lambda app, storage, log: FakeProc()
    )
    rid = _repo_id(client, "Sandflow-ai/sand3d")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded", job.get("log_tail")
    assert job["pid"] == 4243


def test_launch_blender_addon(client, monkeypatch):
    class FakeProc:
        pid = 4567

    monkeypatch.setattr(
        hub_launcher, "install_blender_addon",
        lambda repo, storage, log: (Path("C:/fake/blender.exe"), Path("C:/fake/addons/sverchok")),
    )
    monkeypatch.setattr(
        hub_launcher.subprocess, "Popen",
        lambda *a, **k: FakeProc(),
    )
    rid = _repo_id(client, "nortikin/sverchok")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded", job.get("log_tail")
    assert job["pid"] == 4567
    assert "Blender + addon sverchok" in job["message"]


def test_launch_jupyter_starts_lab(client, monkeypatch):
    class FakeProc:
        pid = 4455

    monkeypatch.setattr(hub_launcher, "_ensure_jupyter", lambda app, storage, log: None)
    monkeypatch.setattr(
        hub_launcher, "_launch_jupyter",
        lambda app, storage, log: (FakeProc(), "http://127.0.0.1:9/lab?token=t"),
    )
    rid = _repo_id(client, "bernhard-42/jupyter-cadquery")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded", job.get("log_tail")
    assert job["pid"] == 4455
    assert "JupyterLab" in job["message"]


def test_launch_npm_cli_opens_terminal(client, monkeypatch):
    class FakeProc:
        pid = 4343

    monkeypatch.setattr(hub_launcher, "_ensure_npm_cli", lambda app, storage, log: None)
    monkeypatch.setattr(
        hub_launcher, "_launch_npm_cli", lambda app, storage, log: FakeProc()
    )
    rid = _repo_id(client, "tscircuit/tscircuit")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded", job.get("log_tail")
    assert job["pid"] == 4343
    assert "Terminal CLI" in job["message"]


def test_launch_dry_run_reaches_success(client, monkeypatch):
    monkeypatch.setenv("PROJET_CAO_LAUNCH_DRY_RUN", "1")
    rid = _repo_id(client, "openscad/openscad")
    response = client.post(f"/api/repos/{rid}/launch")
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "succeeded"
    assert "DRY RUN" in job["log_tail"]


def test_stop_finished_job_conflict(client, monkeypatch):
    monkeypatch.setenv("PROJET_CAO_LAUNCH_DRY_RUN", "1")
    rid = _repo_id(client, "openscad/openscad")
    job_id = client.post(f"/api/repos/{rid}/launch").json()["job_id"]
    _wait_job(client, job_id)
    assert client.post(f"/api/launch/jobs/{job_id}/stop").status_code == 409


def _fake_hub(tmp_path):
    clone = tmp_path / "hub" / "1_demo"
    (clone / "models").mkdir(parents=True)
    (clone / "models" / "a.scad").write_text("cube(1);" * 100, encoding="utf-8")
    return clone


def _jobs_db(tmp_path, status=None):
    db = tmp_path / "jobs.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE launch_jobs (id INTEGER PRIMARY KEY, status TEXT)")
    if status:
        con.execute("INSERT INTO launch_jobs (status) VALUES (?)", (status,))
    con.commit()
    con.close()
    return db


def test_cache_info_counts_clones(tmp_path):
    _fake_hub(tmp_path)
    info = hub_launcher.cache_info(tmp_path)
    assert info["count"] == 1
    assert info["size_mb"] >= 0


def test_clear_cache_removes_clones(tmp_path):
    clone = _fake_hub(tmp_path)
    out = hub_launcher.clear_cache(tmp_path, _jobs_db(tmp_path))
    assert out["removed"] == 1
    assert out["freed_mb"] >= 0
    assert not clone.exists()


def test_clear_cache_refused_while_job_active(tmp_path):
    clone = _fake_hub(tmp_path)
    with pytest.raises(ValueError):
        hub_launcher.clear_cache(tmp_path, _jobs_db(tmp_path, status="installing"))
    assert clone.exists()


def test_fail_stale_jobs_after_restart(tmp_path):
    db = tmp_path / "jobs.db"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE launch_jobs (id INTEGER PRIMARY KEY, status TEXT,"
        " message TEXT, updated_at TEXT)"
    )
    con.execute("INSERT INTO launch_jobs (status) VALUES ('installing')")
    con.execute("INSERT INTO launch_jobs (status) VALUES ('succeeded')")
    con.commit()
    con.close()
    assert hub_launcher.fail_stale_jobs(db) == 1
    con = sqlite3.connect(db)
    rows = dict(con.execute("SELECT id, status FROM launch_jobs"))
    con.close()
    assert rows[1] == "failed"
    assert rows[2] == "succeeded"


def test_repos_api_marks_launchable(client):
    rows = client.get("/api/repos", params={"limit": 500}).json()
    by = {r["full_name"]: r["launchable"] for r in rows}
    assert by["openscad/openscad"] is True
    assert by["JustinSDK/dotSCAD"] is True
    assert by["leozide/leocad"] is True
    assert by["LibrePCB/LibrePCB"] is True
    assert by["GENIVI/CANdevStudio"] is True
    assert by["Adam-CAD/CADAM"] is False
    assert by["earthtojake/text-to-cad"] is False
    assert by["f-io/LIVI"] is False
    assert by["Kai-Jungsthoefel/SOMA"] is True
    assert by["HakanSeven12/OpenCADStudio"] is True
    assert by["openscad/openscad-playground"] is True
    assert by["mlt131220/Astral3D"] is True
    assert by["CADmium-Co/CADmium"] is True
    assert by["tscircuit/tscircuit"] is True
    assert by["bernhard-42/jupyter-cadquery"] is True
    assert by["nortikin/sverchok"] is True
    assert by["egtwobits/mesh_mesh_align_plus"] is True
    assert by["AFangTeam/PrintLab"] is True
    assert by["pascalorg/editor"] is True
    assert by["Sandflow-ai/sand3d"] is True
    assert by["hannobraun/fornjot"] is True
    assert by["flyfish-dev/file-viewer"] is False
    assert by["partcad/partcad"] is True
    assert by["atopile/atopile"] is True
    assert by["ad-si/awesome-3d-printing"] is True
    assert by["neka-nat/freecad-mcp"] is True
    assert by["U-C4N/Autocad-MCP"] is True
    assert by["puran-water/autocad-mcp"] is True
    assert by["armpro24-blip/cad-cae-copilot"] is True
    assert by["daobataotie/CAD-MCP"] is False
    assert by["eyfel/mcp-server-solidworks"] is False
    assert by["realthunder/FreeCAD_assembly3"] is True
    assert by["jaheyns/CfdOF"] is True
    assert by["Haruhi764/OmniCAD-Skill"] is False
    assert by["qcad/qcad"] is True
    assert by["SolidCode/SolidPython"] is True
    assert by["heitzmann/gdspy"] is True
    assert by["linklayer/pyvit"] is True
    assert by["CadQuery/cadquery"] is True
    assert by["gumyr/build123d"] is True
    assert by["OpenGeometry-io/OpenGeometry"] is True
    assert by["gdsfactory/gdsfactory"] is True
    assert by["Open-Cascade-SAS/OCCT"] is False


def test_repos_api_exposes_integration_for_blocked(client):
    rows = client.get("/api/repos", params={"limit": 500}).json()
    by = {r["full_name"]: r for r in rows}
    assert by["openscad/openscad"]["integration"] is None
    blocked = [r for r in rows if not r["launchable"]]
    assert len(blocked) == 39
    for r in blocked:
        assert r["full_name"] in hub_launcher._INTEGRATIONS, r["full_name"]
        intg = r["integration"]
        assert intg["mode"] in ("skills", "mcp", "doc"), r["full_name"]
        assert intg["label"] and intg["unlock"], r["full_name"]
        assert r["block_reason"], r["full_name"]
    assert by["Haruhi764/OmniCAD-Skill"]["integration"]["mode"] == "skills"
    assert by["daobataotie/CAD-MCP"]["integration"]["mode"] == "mcp"
    assert by["mkeeter/antimony"]["integration"]["mode"] == "doc"


def test_integrate_doc_mode_returns_fiche(client):
    rid = _repo_id(client, "mkeeter/antimony")
    r = client.post(f"/api/repos/{rid}/integrate")
    assert r.status_code == 200
    data = r.json()
    assert data["mode"] == "doc"
    assert "Qt" in data["unlock"]
    assert data["reason"]
    assert "job_id" not in data


def test_integrate_refuses_launchable_repo(client):
    rid = _repo_id(client, "openscad/openscad")
    r = client.post(f"/api/repos/{rid}/integrate")
    assert r.status_code == 409


def test_integrate_skill_job_copies_skills(client, monkeypatch):
    def fake_install(repo, storage, log):
        return {"count": 1, "paths": ["C:/fake/skills/omnicad-skill"], "suite": False}

    monkeypatch.setattr(hub_launcher, "install_skills", fake_install)
    rid = _repo_id(client, "Haruhi764/OmniCAD-Skill")
    r = client.post(f"/api/repos/{rid}/integrate")
    assert r.status_code == 200
    data = r.json()
    assert data["mode"] == "skills"
    job = _wait_job(client, data["job_id"])
    assert job["status"] == "succeeded", job.get("log_tail")
    assert "1 skill(s)" in job["message"]


def test_copy_skills_flattens_suite(tmp_path):
    src = tmp_path / "src"
    skill = src / "skills" / "alpha"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: alpha-skill\ndescription: test\n---\n", encoding="utf-8"
    )
    target = tmp_path / "out"
    result = hub_launcher._copy_skills(src, target, "suite__slug", tmp_path / "log.txt")
    assert result["count"] == 1
    assert not result["suite"]
    assert (target / "alpha-skill" / "SKILL.md").exists()


def test_copy_skills_root_skill_copies_repo_once(tmp_path):
    src = tmp_path / "src"
    (src / "subskills" / "draw").mkdir(parents=True)
    (src / "SKILL.md").write_text(
        "---\nname: solidworks-skill\ndescription: test\n---\n", encoding="utf-8"
    )
    (src / "subskills" / "draw" / "SKILL.md").write_text(
        "---\nname: draw\ndescription: test\n---\n", encoding="utf-8"
    )
    target = tmp_path / "out"
    result = hub_launcher._copy_skills(src, target, "slug", tmp_path / "log.txt")
    assert result["root"] is True
    assert result["count"] == 2
    assert (target / "solidworks-skill" / "SKILL.md").exists()
    assert (target / "solidworks-skill" / "subskills" / "draw" / "SKILL.md").exists()
    assert not (target / "draw").exists()


def test_copy_skills_extracts_skill_archives(tmp_path):
    src = tmp_path / "src"
    (src / "skills").mkdir(parents=True)
    archive = src / "skills" / "alpha.skill"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("alpha/SKILL.md", "---\nname: alpha\n---\n")
    target = tmp_path / "out"
    result = hub_launcher._copy_skills(src, target, "slug", tmp_path / "log.txt")
    assert result["count"] == 1
    assert (target / "alpha" / "SKILL.md").exists()


def test_copy_skills_defers_huge_suite(tmp_path):
    src = tmp_path / "src"
    (src / "skills").mkdir(parents=True)
    for i in range(41):
        with zipfile.ZipFile(src / "skills" / f"s{i}.skill", "w") as bundle:
            bundle.writestr(f"s{i}/SKILL.md", f"---\nname: s{i}\n---\n")
    target = tmp_path / "out"
    result = hub_launcher._copy_skills(src, target, "slug", tmp_path / "log.txt")
    assert result.get("deferred") is True
    assert result["count"] == 41
    assert (src / "skills_extracted" / "s0" / "SKILL.md").exists()
    assert not target.exists() or not any(target.iterdir())


def test_copy_skills_keeps_large_suite_under_slug(tmp_path):
    src = tmp_path / "src"
    for i in range(9):
        skill = src / "skills" / f"s{i}"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: s{i}\n---\n", encoding="utf-8")
    target = tmp_path / "out"
    result = hub_launcher._copy_skills(src, target, "suite__slug", tmp_path / "log.txt")
    assert result["suite"] is True
    assert result["count"] == 9
    assert (target / "suite__slug" / "skills" / "s0" / "SKILL.md").exists()

