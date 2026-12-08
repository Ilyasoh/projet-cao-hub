"""
Projet CAO - Backup robuste (Phase 0)
Cree un zip date contenant : master.db (copie coherente via SQLite backup API),
storage/ (fichiers CAO), code platform_pc, Projet_CAO.txt, ROADMAP.
Inclut manifest.json avec SHA-256 de chaque fichier.

Usage:
  python3 backup.py                 -> cree backups/backup_YYYYMMDD_HHMMSS.zip
  python3 backup.py --verify ZIP    -> verifie manifest + hashes + compte les repos
"""
import hashlib
import json
import shutil
import sqlite3
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # Projet_CAO/
BACKUPS = ROOT / "backups"
EXCLUDE_DIRS = {".venv", ".venv-win", "dist", "build", "__pycache__", "logs", "backups"}
EXCLUDE_SUFFIX = {".pyc"}


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def collect_files(stage: Path):
    """Copie le contenu utile dans le dossier de staging, retourne la liste relative."""
    copied = []

    def copy_one(src: Path, rel: str):
        dst = stage / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "logs", ".venv", ".venv-win", "dist", "build"))
            for p in dst.rglob("*"):
                if p.is_file():
                    copied.append(str(p.relative_to(stage)))
        elif src.exists():
            shutil.copy2(src, dst)
            copied.append(rel)

    # Base coherente via l'API backup de SQLite (copie meme serveur en marche)
    db_src = ROOT / "master.db"
    if db_src.exists():
        dst = stage / "master.db"
        src_con = sqlite3.connect(db_src)
        dst_con = sqlite3.connect(dst)
        with dst_con:
            src_con.backup(dst_con)
        dst_con.close()
        src_con.close()
        copied.append("master.db")
    for name in (".gitignore", "Projet_CAO.txt", "ROADMAP_PHASES_ROBUSTE.txt", "repos_master.csv"):
        copy_one(ROOT / name, name)
    copy_one(ROOT / "platform_pc", "platform_pc")
    if (ROOT / "storage").exists():
        copy_one(ROOT / "storage", "storage")
    return sorted(set(copied))


def create_backup() -> Path:
    BACKUPS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    stage = BACKUPS / f".stage_{ts}"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    try:
        files = collect_files(stage)
        manifest = []
        for rel in files:
            p = stage / rel
            manifest.append({"path": rel, "size": p.stat().st_size, "sha256": sha256_file(p)})
        # Compte des repos dans la copie de la base
        repos = None
        db_copy = stage / "master.db"
        if db_copy.exists():
            con = sqlite3.connect(db_copy)
            repos = con.execute("SELECT COUNT(*) FROM repos").fetchone()[0]
            con.close()
        meta = {
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "root": "Projet_CAO",
            "repos": repos,
            "files": manifest,
        }
        (stage / "manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        zip_path = BACKUPS / f"backup_{ts}.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(stage.rglob("*")):
                if p.is_file():
                    z.write(p, p.relative_to(stage))
        print(f"BACKUP_PATH={zip_path}")
        print(f"BACKUP_SHA256={sha256_file(zip_path)}")
        print(f"BACKUP_SIZE={zip_path.stat().st_size}")
        print(f"REPOS={repos}")
        print(f"FILES={len(manifest)}")
        return zip_path
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def verify_backup(zip_path: Path) -> bool:
    print(f"Verification de {zip_path}")
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())
        if "manifest.json" not in names:
            print("ECHEC: manifest.json absent")
            return False
        meta = json.loads(z.read("manifest.json"))
        bad = 0
        for entry in meta["files"]:
            rel = entry["path"]
            if rel not in names:
                print(f"ECHEC manquant dans le zip: {rel}")
                bad += 1
                continue
            h = hashlib.sha256()
            size = 0
            with z.open(rel) as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
                    size += len(chunk)
            if h.hexdigest() != entry["sha256"] or size != entry["size"]:
                print(f"ECHEC hash/taille: {rel}")
                bad += 1
        # Test restauration reelle de la base
        tmp_db = BACKUPS / f".restore_test_{zip_path.stem}.db"
        try:
            with z.open("master.db") as src, open(tmp_db, "wb") as out:
                shutil.copyfileobj(src, out)
            con = sqlite3.connect(tmp_db)
            integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
            repos = con.execute("SELECT COUNT(*) FROM repos").fetchone()[0]
            con.close()
        finally:
            tmp_db.unlink(missing_ok=True)
        print(f"integrite base restauree: {integrity}")
        print(f"repos dans la base restauree: {repos} (manifest: {meta.get('repos')})")
        if bad == 0 and integrity == "ok" and repos == meta.get("repos"):
            print("VERIFICATION OK")
            return True
        print("VERIFICATION ECHEC")
        return False


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--verify":
        ok = verify_backup(Path(sys.argv[2]))
        sys.exit(0 if ok else 1)
    create_backup()
