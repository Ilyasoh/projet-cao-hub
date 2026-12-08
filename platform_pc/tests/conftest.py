"""Fixture pytest Phase 1.4: base copiee en tmp, storage tmp, app importee apres env."""
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent  # platform_pc/
ROOT = BASE.parent
_TMP = Path(os.environ.get("TMPDIR", "/tmp")) / "projet_cao_tests"
_TMP.mkdir(parents=True, exist_ok=True)
TEST_DB = _TMP / "master_test.db"
TEST_STORAGE = _TMP / "storage_test"

# Copie fraiche de la vraie base (141 repos) + checkpoint WAL pour coherence
con = sqlite3.connect(ROOT / "master.db")
try:
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
finally:
    con.close()
shutil.copy2(ROOT / "master.db", TEST_DB)
if TEST_STORAGE.exists():
    shutil.rmtree(TEST_STORAGE)

os.environ["PROJET_CAO_DB"] = str(TEST_DB)
os.environ["PROJET_CAO_STORAGE"] = str(TEST_STORAGE)
os.environ["CAD_PYTHON"] = sys.executable  # venv pytest = venv avec build123d

sys.path.insert(0, str(BASE))


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient
    import app as appmod

    with TestClient(appmod.app) as c:
        yield c


@pytest.fixture(scope="session")
def project_id(client):
    r = client.get("/api/projects")
    assert r.status_code == 200 and r.json(), "projet graine manquant"
    return r.json()[0]["id"]
