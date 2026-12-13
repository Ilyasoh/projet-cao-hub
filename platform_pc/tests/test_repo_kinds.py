"""Reclassement des 141 repos par type lançable (runnable_kind)."""
import csv
import sqlite3
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
ROOT = BASE.parent

KINDS = {"gui", "web", "cli", "mcp", "lib", "plugin", "data", "resource"}


def _mapping():
    from tools.classify_repos import MAPPING

    return MAPPING


def _repo_names():
    import app

    con = sqlite3.connect(app.DB_PATH)
    try:
        return {r[0] for r in con.execute("SELECT full_name FROM repos")}
    finally:
        con.close()


def test_mapping_covers_all_repos_exactly():
    mapping = _mapping()
    assert len(mapping) == 141
    assert set(mapping) == _repo_names()


def test_mapping_uses_only_known_kinds():
    assert set(_mapping().values()) <= KINDS


def test_api_exposes_kind_for_every_repo(client):
    rows = client.get("/api/repos", params={"limit": 500}).json()
    assert len(rows) == 141
    assert all(r["runnable_kind"] in KINDS for r in rows)


def test_api_filters_by_kind(client):
    rows = client.get("/api/repos", params={"kind": "lib", "limit": 500}).json()
    assert rows and all(r["runnable_kind"] == "lib" for r in rows)


def test_api_rejects_unknown_kind(client):
    assert client.get("/api/repos", params={"kind": "banana"}).status_code == 422


def test_csv_carries_kinds():
    with (ROOT / "repos_master.csv").open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 141
    assert all(r["runnable_kind"] in KINDS for r in rows)
