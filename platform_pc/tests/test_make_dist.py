"""Pack portable ProjetCAO : base seedee, arborescence, zip et base frozen."""
import sqlite3
import sys
import zipfile
from pathlib import Path

import pytest

import hub_launcher

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))
import make_dist  # noqa: E402


def _fake_catalog_db(path):
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE repos (id INTEGER PRIMARY KEY, full_name TEXT);
        CREATE TABLE categories (code TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE projects (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE parts (id INTEGER PRIMARY KEY, project_id INTEGER);
        CREATE TABLE documents (id INTEGER PRIMARY KEY, project_id INTEGER);
        CREATE TABLE launch_jobs (id INTEGER PRIMARY KEY, repo_id INTEGER);
        CREATE TABLE macro_runs (id INTEGER PRIMARY KEY);
        CREATE TABLE change_requests (id INTEGER PRIMARY KEY);
        INSERT INTO repos(full_name) VALUES ('a/b'), ('c/d');
        INSERT INTO categories VALUES ('A', 'CAO');
        INSERT INTO projects(name) VALUES ('P1');
        INSERT INTO parts(project_id) VALUES (1);
        INSERT INTO documents(project_id) VALUES (1);
        INSERT INTO launch_jobs(repo_id) VALUES (1);
        INSERT INTO macro_runs DEFAULT VALUES;
        INSERT INTO change_requests DEFAULT VALUES;
        """
    )
    con.commit()
    con.close()


def test_make_seed_db_keeps_catalog_and_drops_user_data(tmp_path):
    src = tmp_path / "master.db"
    dst = tmp_path / "seed.db"
    _fake_catalog_db(src)
    make_dist.make_seed_db(src, dst)
    con = sqlite3.connect(dst)
    try:
        counts = {
            t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("repos", "categories", "projects", "parts", "documents",
                      "launch_jobs", "macro_runs", "change_requests")
        }
    finally:
        con.close()
    assert counts["repos"] == 2 and counts["categories"] == 1
    assert counts["projects"] == 0 and counts["parts"] == 0
    assert counts["documents"] == 0 and counts["launch_jobs"] == 0
    assert counts["macro_runs"] == 0 and counts["change_requests"] == 0
    assert src.exists()


def test_assemble_portable_builds_folder_and_zip(tmp_path):
    exe_dir = tmp_path / "dist" / "ProjetCAO"
    (exe_dir / "_internal").mkdir(parents=True)
    (exe_dir / "ProjetCAO.exe").write_bytes(b"MZ")
    (exe_dir / "_internal" / "python313.dll").write_bytes(b"dll")
    hub = tmp_path / "hub"
    hub.mkdir()
    (hub / "package.json").write_text("{}", encoding="utf-8")
    src_db = tmp_path / "master.db"
    _fake_catalog_db(src_db)

    out = tmp_path / "portable"
    zip_path = tmp_path / "ProjetCAO_portable.zip"
    make_dist.assemble_portable(exe_dir, out, src_db, hub_dir=hub, zip_path=zip_path)

    app_dir = out / "ProjetCAO"
    assert (app_dir / "ProjetCAO.exe").read_bytes() == b"MZ"
    assert (app_dir / "_internal" / "python313.dll").exists()
    assert (app_dir / "hub" / "package.json").exists()
    assert (app_dir / "Demarrer.bat").exists()
    assert (app_dir / "Installer_Demarrage.bat").exists()
    assert (app_dir / "README.txt").exists()
    con = sqlite3.connect(app_dir / "master.db")
    try:
        assert con.execute("SELECT COUNT(*) FROM repos").fetchone()[0] == 2
        assert con.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0
    finally:
        con.close()
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())
    assert "ProjetCAO/ProjetCAO.exe" in names
    assert "ProjetCAO/master.db" in names


def test_assemble_portable_refuses_missing_exe(tmp_path):
    with pytest.raises(FileNotFoundError):
        make_dist.assemble_portable(tmp_path / "vide", tmp_path / "out", tmp_path / "x.db")


def test_app_base_uses_exe_dir_when_frozen(monkeypatch, tmp_path):
    fake = tmp_path / "ProjetCAO.exe"
    monkeypatch.setattr(hub_launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(hub_launcher.sys, "executable", str(fake))
    assert hub_launcher._app_base() == fake.parent
