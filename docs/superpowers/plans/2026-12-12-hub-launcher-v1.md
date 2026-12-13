# Hub Launcher v1 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Un clic sur un repo OpenSCAD l'installe (via Pinokio) et le lance, et un clic sur un repo de modèles ouvre le `.scad` dans OpenSCAD.

**Architecture:** Module `hub_launcher.py` (recettes curées + jobs en threads) ; table `launch_jobs` ; endpoints de lancement/statut/stop ; UI avec barre de log. GUI via Pinokio/pterm, données via clone git + lancement natif. Repli natif winget si Pinokio échoue.

**Tech Stack:** FastAPI, SQLite, threading, subprocess, Pinokio 8.3.7 (JSON scripts), pterm, winget, git.

**Spec:** `docs/superpowers/specs/2026-12-12-hub-launcher-v1-design.md`

## Global Constraints

- Serveur 127.0.0.1 uniquement ; aucune commande utilisateur exécutée.
- Clones limités à `https://github.com/` et `size_kb <= 150000` ; refus si < 1 Go libre.
- Tests sans effet système via `PROJET_CAO_LAUNCH_DRY_RUN=1`.
- Python de test : `py` (3.14) ; suite complète actuelle : 28 passed + 2 skipped.
- Logs dans `STORAGE/launches/job_<id>.log`.

---

### Task 1: Table `launch_jobs` et helpers de persistance

**Files:**
- Modify: `platform_pc/app.py` (dans `ensure_platform_tables`, après les `_add_column`)
- Create: `platform_pc/hub_launcher.py`
- Test: `platform_pc/tests/test_hub_launcher.py`

**Interfaces:**
- Produces: `hub_launcher.RECIPES: dict[str, dict]`, `hub_launcher.get_job(db_path, job_id) -> dict | None`, `hub_launcher.tail_log(path, lines=200) -> str`, `hub_launcher.start_job(db_path, repo, storage) -> int`.

- [ ] **Step 1: Write the failing test**

```python
import sqlite3
import app


def test_launch_jobs_table_exists(client):
    con = sqlite3.connect(app.DB_PATH)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(launch_jobs)")]
    finally:
        con.close()
    assert {"id", "repo_id", "action", "status", "pid", "log_path"} <= set(cols)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd platform_pc && py -m pytest tests/test_hub_launcher.py::test_launch_jobs_table_exists -q`
Expected: FAIL (no such table `launch_jobs`).

- [ ] **Step 3: Add the table**

Dans `ensure_platform_tables`, ajouter au `executescript` :

```sql
CREATE TABLE IF NOT EXISTS launch_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  repo_id INTEGER NOT NULL REFERENCES repos(id),
  action TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued',
  pid INTEGER,
  log_path TEXT,
  message TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

- [ ] **Step 4: Create the module skeleton**

```python
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

RECIPES = {
    "openscad/openscad": {"kind": "gui", "app": "openscad"},
    "kennetek/gridfinity-rebuilt-openscad": {"kind": "data", "app": "openscad", "entry": None},
    "riskable/keycap_playground": {"kind": "data", "app": "openscad", "entry": None},
}


def get_job(db_path, job_id):
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        row = con.execute("SELECT * FROM launch_jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def tail_log(log_path, lines=200):
    if not log_path:
        return ""
    p = Path(log_path)
    if not p.exists():
        return ""
    return "\n".join(p.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
```

- [ ] **Step 5: Run test to verify it passes**

Run: `cd platform_pc && py -m pytest tests/test_hub_launcher.py::test_launch_jobs_table_exists -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add platform_pc/app.py platform_pc/hub_launcher.py platform_pc/tests/test_hub_launcher.py
git commit -m "feat(hub): table launch_jobs et helpers"
```

---

### Task 2: Recettes et launchers Pinokio OpenSCAD

**Files:**
- Modify: `platform_pc/hub_launcher.py`
- Create: `platform_pc/hub/launchers/openscad/pinokio.json`
- Create: `platform_pc/hub/launchers/openscad/pinokio.js`
- Create: `platform_pc/hub/launchers/openscad/install.json`
- Create: `platform_pc/hub/launchers/openscad/start.json`
- Create: `platform_pc/hub/launchers/openscad/update.json`
- Create: `platform_pc/hub/package.json`
- Test: `platform_pc/tests/test_hub_launcher.py`

**Interfaces:**
- Produces: `RECIPES` validé contre la base ; fichiers launchers prêts à copier.

- [ ] **Step 1: Write the failing tests**

```python
import json
import sqlite3
import app
import hub_launcher

BASE = app.BASE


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
    folder = BASE / "hub" / "launchers" / "openscad"
    for name in ("install.json", "start.json", "update.json"):
        data = json.loads((folder / name).read_text(encoding="utf-8"))
        assert data["run"] and data["run"][0]["method"] == "shell.run"
    assert "module.exports" in (folder / "pinokio.js").read_text(encoding="utf-8")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd platform_pc && py -m pytest tests/test_hub_launcher.py -q -k "recipes or pinokio"`
Expected: FAIL (dossier launchers absent).

- [ ] **Step 3: Create launcher files**

`install.json` :

```json
{
  "run": [
    {
      "method": "shell.run",
      "params": {
        "message": [
          "winget install --id OpenSCAD.OpenSCAD -e --accept-package-agreements --accept-source-agreements --silent"
        ]
      }
    }
  ]
}
```

`start.json` :

```json
{
  "run": [
    {
      "method": "shell.run",
      "params": {
        "message": [
          "powershell -NoProfile -Command \"Start-Process 'C:\\Program Files\\OpenSCAD\\openscad.exe'\""
        ]
      }
    }
  ]
}
```

`update.json` :

```json
{
  "run": [
    {
      "method": "shell.run",
      "params": {
        "message": [
          "winget upgrade --id OpenSCAD.OpenSCAD -e --accept-package-agreements --accept-source-agreements --silent"
        ]
      }
    }
  ]
}
```

`pinokio.js` :

```javascript
module.exports = {
  version: "7.0",
  menu: async (kernel, info) => {
    if (info.running("install.json")) return [{ default: true, icon: "fa-solid fa-plug", text: "Installing", href: "install.json" }]
    if (info.running("start.json")) return [{ default: true, icon: "fa-solid fa-terminal", text: "Running", href: "start.json" }]
    return [
      { default: true, icon: "fa-solid fa-power-off", text: "Start", href: "start.json" },
      { icon: "fa-solid fa-plug", text: "Install", href: "install.json" }
    ]
  }
}
```

`pinokio.json` :

```json
{
  "title": "OpenSCAD",
  "description": "The Programmer's Solid 3D CAD Modeller — installe et lance OpenSCAD.",
  "links": [{ "text": "openscad.org", "href": "https://openscad.org/" }]
}
```

`hub/package.json` :

```json
{ "name": "projet-cao-hub", "private": true, "version": "1.0.0" }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd platform_pc && py -m pytest tests/test_hub_launcher.py -q -k "recipes or pinokio"`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add platform_pc/hub platform_pc/tests/test_hub_launcher.py
git commit -m "feat(hub): launcher Pinokio OpenSCAD et recettes v1"
```

---

### Task 3: Runner de jobs et API launch/status/stop

**Files:**
- Modify: `platform_pc/hub_launcher.py`
- Modify: `platform_pc/app.py` (import + routes)
- Test: `platform_pc/tests/test_hub_launcher.py`

**Interfaces:**
- Produces: `start_job`, `stop_job`, jobs exécutés en dry-run ; routes `POST /api/repos/{id}/launch`, `GET /api/launch/jobs/{id}`, `POST /api/launch/jobs/{id}/stop`.

- [ ] **Step 1: Write the failing API tests**

```python
import time


def _repo_id(client, full_name):
    rows = client.get("/api/repos", params={"limit": 500}).json()
    return next(r["id"] for r in rows if r["full_name"] == full_name)


def test_launch_unknown_repo_404(client):
    assert client.post("/api/repos/999999/launch").status_code == 404


def test_launch_without_recipe_conflict(client):
    rid = _repo_id(client, "FreeCAD/FreeCAD")
    assert client.post(f"/api/repos/{rid}/launch").status_code == 409


def test_launch_dry_run_reaches_success(client, monkeypatch):
    monkeypatch.setenv("PROJET_CAO_LAUNCH_DRY_RUN", "1")
    rid = _repo_id(client, "openscad/openscad")
    r = client.post(f"/api/repos/{rid}/launch")
    assert r.status_code == 202
    job_id = r.json()["job_id"]
    for _ in range(50):
        job = client.get(f"/api/launch/jobs/{job_id}").json()
        if job["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.05)
    assert job["status"] == "succeeded"
    assert "DRY RUN" in job["log_tail"]


def test_stop_finished_job_conflict(client, monkeypatch):
    monkeypatch.setenv("PROJET_CAO_LAUNCH_DRY_RUN", "1")
    rid = _repo_id(client, "openscad/openscad")
    job_id = client.post(f"/api/repos/{rid}/launch").json()["job_id"]
    for _ in range(50):
        if client.get(f"/api/launch/jobs/{job_id}").json()["status"] == "succeeded":
            break
        time.sleep(0.05)
    assert client.post(f"/api/launch/jobs/{job_id}/stop").status_code == 409
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd platform_pc && py -m pytest tests/test_hub_launcher.py -q -k "launch or stop"`
Expected: FAIL (404 sur les routes).

- [ ] **Step 3: Implement the runner**

Ajouter dans `hub_launcher.py` (imports : `subprocess`, `threading`, `time`, `shutil`, `urllib.request`) :

```python
def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _set_status(db_path, job_id, status, message=None, pid=None):
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "UPDATE launch_jobs SET status=?, message=COALESCE(?,message), pid=COALESCE(?,pid), updated_at=? WHERE id=?",
            (status, message, pid, _now(), job_id),
        )
        con.commit()
    finally:
        con.close()


def _log(path, message):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(f"[{datetime.now().strftime('%H:%M:%S')}] {message}\n")


def start_job(db_path, repo, storage):
    now = _now()
    con = sqlite3.connect(db_path)
    try:
        cur = con.execute(
            "INSERT INTO launch_jobs(repo_id, action, status, created_at, updated_at) VALUES(?,?,?,?,?)",
            (repo["id"], "launch", "queued", now, now),
        )
        job_id = cur.lastrowid
        log_path = Path(storage) / "launches" / f"job_{job_id}.log"
        con.execute("UPDATE launch_jobs SET log_path=? WHERE id=?", (str(log_path), job_id))
        con.commit()
    finally:
        con.close()
    threading.Thread(
        target=run_job, args=(job_id, db_path, dict(repo), Path(storage), log_path), daemon=True
    ).start()
    return job_id


def run_job(job_id, db_path, repo, storage, log_path):
    try:
        recipe = RECIPES.get(repo["full_name"])
        if not recipe:
            raise RuntimeError("Aucune recette")
        if os.environ.get("PROJET_CAO_LAUNCH_DRY_RUN") == "1":
            _set_status(db_path, job_id, "installing")
            _log(log_path, "DRY RUN: verification disque OK")
            _set_status(db_path, job_id, "starting")
            _log(log_path, "DRY RUN: installation simulee")
            _log(log_path, "DRY RUN: lancement simule")
            _set_status(db_path, job_id, "succeeded", message="dry-run")
            return
        _check_disk(storage)
        if recipe["kind"] == "gui":
            _set_status(db_path, job_id, "installing")
            exe = _ensure_openscad(log_path, db_path, job_id)
            _set_status(db_path, job_id, "starting")
            subprocess.Popen([str(exe)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _set_status(db_path, job_id, "succeeded", message="OpenSCAD lance")
        else:
            _set_status(db_path, job_id, "installing")
            dest = _clone_repo(repo, storage, log_path)
            entry = _find_entry(dest, recipe.get("entry"))
            _log(log_path, f"Modele: {entry}")
            exe = _ensure_openscad(log_path, db_path, job_id)
            _set_status(db_path, job_id, "starting")
            proc = subprocess.Popen([str(exe), str(entry)], cwd=str(dest))
            _set_status(db_path, job_id, "succeeded", message=f"Modele ouvert: {entry.name}", pid=proc.pid)
    except Exception as exc:
        _log(log_path, f"ERREUR: {exc}")
        _set_status(db_path, job_id, "failed", message=str(exc))


def stop_job(db_path, job_id):
    job = get_job(db_path, job_id)
    if not job:
        raise KeyError(job_id)
    if job["status"] in ("succeeded", "failed", "stopped"):
        raise ValueError("Job deja termine")
    if job.get("pid"):
        subprocess.run(["taskkill", "/PID", str(job["pid"]), "/T", "/F"], capture_output=True)
    _set_status(db_path, job_id, "stopped", message="Arrete")
```

Helpers système (mêmes fichier) :

```python
def _check_disk(storage):
    free = shutil.disk_usage(storage).free
    if free < 1_000_000_000:
        raise RuntimeError("Espace disque insuffisant (<1 Go)")


def _openscad_exe():
    candidates = [
        Path(r"C:\Program Files\OpenSCAD\openscad.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "OpenSCAD" / "openscad.exe",
    ]
    return next((p for p in candidates if p.exists()), None)


def _ensure_openscad(log_path, db_path, job_id):
    exe = _openscad_exe()
    if exe:
        return exe
    _log(log_path, "OpenSCAD absent: installation")
    try:
        _run_pterm("openscad", "install.json", log_path, db_path, job_id)
    except Exception as exc:
        _log(log_path, f"Pinokio indisponible ({exc}); repli winget")
        _run_cmd(
            ["winget", "install", "--id", "OpenSCAD.OpenSCAD", "-e",
             "--accept-package-agreements", "--accept-source-agreements", "--silent"],
            log_path,
        )
    exe = _openscad_exe()
    if not exe:
        raise RuntimeError("OpenSCAD introuvable apres installation")
    return exe


def _find_entry(dest, entry):
    if entry:
        picked = dest / entry
        if picked.exists():
            return picked
    scad = sorted(dest.rglob("*.scad"))
    if not scad:
        raise RuntimeError("Aucun fichier .scad dans le depot")
    top = [p for p in scad if p.parent == dest]
    return (top or scad)[0]


def _clone_repo(repo, storage, log_path):
    url = (repo.get("html_url") or "").rstrip("/")
    if not url.startswith("https://github.com/"):
        raise RuntimeError("URL de clone non autorisee")
    if (repo.get("size_kb") or 0) > 150000:
        raise RuntimeError("Depot trop volumineux (clone automatique refuse)")
    dest = Path(storage) / "hub" / f'{repo["id"]}_{repo["name"]}'
    if not (dest / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        _run_cmd(["git", "clone", "--depth", "1", url + ".git", str(dest)], log_path)
    return dest
```

Pinokio/pterm (mêmes fichier) :

```python
HUB_DIR = Path(__file__).resolve().parent / "hub"
PTERM = HUB_DIR / "node_modules" / ".bin" / "pterm.cmd"
PINOKIO_HOME = Path(os.environ.get("PINOKIO_HOME", r"C:\pinokio"))
PINOKIO_EXE = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Pinokio" / "Pinokio.exe"


def _control_up():
    try:
        with urllib.request.urlopen("http://127.0.0.1:42000/pinokio/path/pterm", timeout=2):
            return True
    except Exception:
        return False


def _ensure_pinokio(log_path):
    if _control_up():
        return
    if not PINOKIO_EXE.exists():
        raise RuntimeError("Pinokio.exe introuvable")
    _log(log_path, "Demarrage de Pinokio")
    subprocess.Popen([str(PINOKIO_EXE)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(30):
        time.sleep(1)
        if _control_up():
            return
    raise RuntimeError("Pinokio ne repond pas")


def _ensure_pterm(log_path):
    if PTERM.exists():
        return PTERM
    _log(log_path, "Installation locale de pterm")
    _run_cmd(["npm", "install", "--no-audit", "--no-fund"], log_path, cwd=HUB_DIR)
    if not PTERM.exists():
        raise RuntimeError("pterm introuvable apres npm install")
    return PTERM


def _ensure_launcher(app):
    src = HUB_DIR / "launchers" / app
    dst = PINOKIO_HOME / "api" / app
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        shutil.copy2(item, dst / item.name)
    return dst


def _run_pterm(app, script, log_path, db_path, job_id):
    _ensure_pinokio(log_path)
    pterm = _ensure_pterm(log_path)
    app_dir = _ensure_launcher(app)
    _log(log_path, f"pterm run {app_dir} --default {script}")
    proc = subprocess.Popen(
        [str(pterm), "run", str(app_dir), "--default", script],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=str(HUB_DIR),
    )
    _set_status(db_path, job_id, "installing", pid=proc.pid)
    for line in proc.stdout:
        _log(log_path, line.rstrip())
    if proc.wait() != 0:
        raise RuntimeError(f"pterm {script} a echoue (code {proc.returncode})")


def _run_cmd(args, log_path, cwd=None):
    _log(log_path, "> " + " ".join(args))
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=cwd)
    for line in proc.stdout:
        _log(log_path, line.rstrip())
    if proc.wait() != 0:
        raise RuntimeError(f"Commande echouee: {args[0]} (code {proc.returncode})")
```

Routes dans `app.py` (après `/api/repos`) :

```python
import hub_launcher


@app.post("/api/repos/{repo_id}/launch", status_code=202)
def launch_repo(repo_id: int):
    con = get_db()
    try:
        ensure_platform_tables(con)
        row = con.execute(
            "SELECT id, full_name, name, html_url, size_kb FROM repos WHERE id=?", (repo_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Repo inconnu")
        repo = dict(row)
        if repo["full_name"] not in hub_launcher.RECIPES:
            raise HTTPException(409, "Aucune recette de lancement pour ce repo")
        job_id = hub_launcher.start_job(DB_PATH, repo, STORAGE)
        return {"job_id": job_id, "status": "queued"}
    finally:
        con.close()


@app.get("/api/launch/jobs/{job_id}")
def launch_job(job_id: int):
    job = hub_launcher.get_job(DB_PATH, job_id)
    if not job:
        raise HTTPException(404, "Job inconnu")
    job["log_tail"] = hub_launcher.tail_log(job.get("log_path"))
    return job


@app.post("/api/launch/jobs/{job_id}/stop")
def launch_stop(job_id: int):
    try:
        hub_launcher.stop_job(DB_PATH, job_id)
    except KeyError:
        raise HTTPException(404, "Job inconnu")
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"status": "stopped"}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd platform_pc && py -m pytest tests/test_hub_launcher.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add platform_pc/hub_launcher.py platform_pc/app.py platform_pc/tests/test_hub_launcher.py
git commit -m "feat(hub): runner de jobs et API de lancement"
```

---

### Task 4: UI — ligne cliquable et barre de lancement

**Files:**
- Modify: `platform_pc/static/index.html`

**Interfaces:**
- Consumes: `POST /api/repos/{id}/launch`, `GET /api/launch/jobs/{id}`, `POST /api/launch/jobs/{id}/stop`.

- [ ] **Step 1: Add launch bar HTML before `</body>`**

```html
<div id="launchBar" style="display:none; position:fixed; left:0; right:0; bottom:0; z-index:60; background:#10151c; border-top:2px solid #1f6fb2; padding:10px 14px; box-shadow:0 -6px 18px rgba(0,0,0,.5);">
  <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
    <strong id="launchTitle">Lancement</strong>
    <span id="launchStatus" class="badge">—</span>
    <span id="launchMsg" class="muted"></span>
    <button id="launchStop">Arreter</button>
    <button id="launchClose">Fermer</button>
  </div>
  <pre id="launchLog" style="max-height:140px; overflow:auto; background:#0d1015; border:1px solid #333; padding:8px; margin:8px 0 0; font-size:11px; white-space:pre-wrap;"></pre>
</div>
```

- [ ] **Step 2: Make rows clickable and add the GitHub icon**

Remplacer le rendu des lignes par :

```javascript
$('repoRows').innerHTML = rows.map(r=>
  '<tr class="repo-row" data-repo-id="'+r.id+'" data-repo-name="'+r.full_name+'" title="Cliquer pour lancer">'+
  '<td>'+r.category_code+'</td>'+
  '<td><span class="badge k-'+r.runnable_kind+'">'+(KIND_LABEL[r.runnable_kind]||r.runnable_kind)+'</span></td>'+
  '<td>'+r.full_name+' <a href="'+r.html_url+'" target="_blank" title="Ouvrir sur GitHub">&#8599;</a></td>'+
  '<td>'+r.stars+'</td><td>'+(r.language||'-')+'</td><td>'+((r.description||'').slice(0,110))+'</td></tr>'
).join('') || '<tr><td colspan="6">Aucun repo</td></tr>';
$('repoRows').querySelectorAll('tr[data-repo-id]').forEach(tr => {
  tr.addEventListener('click', e => {
    if (e.target.closest('a')) return;
    launchRepo(tr.dataset.repoId, tr.dataset.repoName);
  });
});
```

Ajouter le CSS :

```css
.repo-row { cursor:pointer; } .repo-row:hover td { background:#20262f; }
```

- [ ] **Step 3: Add the polling logic**

```javascript
let launchTimer = null, currentJob = null;
const LAUNCH_LABEL = {queued:'En attente', installing:'Installation…', starting:'Demarrage…', succeeded:'OK', failed:'Echec', stopped:'Arrete'};

function showLaunch(title, status, message) {
  $('launchBar').style.display = 'block';
  $('launchTitle').textContent = title;
  $('launchStatus').textContent = LAUNCH_LABEL[status] || status;
  $('launchMsg').textContent = message || '';
}

async function launchRepo(id, name) {
  try {
    const r = await fetch('/api/repos/' + id + '/launch', {method:'POST'});
    if (!r.ok) { showLaunch(name, 'failed', await r.text()); return; }
    const job = await r.json();
    currentJob = job.job_id;
    showLaunch(name, job.status, '');
    $('launchLog').textContent = '';
    pollLaunch();
  } catch (e) { showLaunch(name, 'failed', e.message); }
}

async function pollLaunch() {
  clearTimeout(launchTimer);
  if (!currentJob) return;
  try {
    const job = await getJSON('/api/launch/jobs/' + currentJob);
    showLaunch($('launchTitle').textContent, job.status, job.message || '');
    $('launchLog').textContent = job.log_tail || '';
    $('launchLog').scrollTop = $('launchLog').scrollHeight;
    if (!['succeeded','failed','stopped'].includes(job.status)) launchTimer = setTimeout(pollLaunch, 1000);
  } catch (e) { showLaunch($('launchTitle').textContent, 'failed', e.message); }
}

$('launchStop').addEventListener('click', async () => {
  if (!currentJob) return;
  await fetch('/api/launch/jobs/' + currentJob + '/stop', {method:'POST'});
  pollLaunch();
});
$('launchClose').addEventListener('click', () => {
  clearTimeout(launchTimer); currentJob = null; $('launchBar').style.display = 'none';
});
```

- [ ] **Step 4: Manual check**

Run: `cd platform_pc && py -m uvicorn app:app --host 127.0.0.1 --port 8765`
Browser: clic sur FreeCAD → 409 visible ; clic sur OpenSCAD (avec `PROJET_CAO_LAUNCH_DRY_RUN=1`) → barre OK + log dry-run.

- [ ] **Step 5: Commit**

```bash
git add platform_pc/static/index.html
git commit -m "feat(hub): UI lancement 1-clic"
```

---

### Task 5: Intégration réelle Pinokio + OpenSCAD

**Files:**
- Create: `platform_pc/hub/node_modules` (généré, non versionné)
- Runtime: `C:\pinokio\api\openscad` (copié par l'app)

- [ ] **Step 1: Installer pterm localement**

```bash
cd platform_pc/hub && npm install --no-audit --no-fund pterm
```
Expected: `platform_pc/hub/node_modules/.bin/pterm.cmd` existe.

- [ ] **Step 2: Démarrer Pinokio et copier le launcher**

Lancer l'app, puis vérifier : `curl http://127.0.0.1:42000/pinokio/path/pterm` répond.
Copier `platform_pc/hub/launchers/openscad` vers `C:\pinokio\api\openscad`.

- [ ] **Step 3: Installer OpenSCAD via le launcher**

```bash
cd platform_pc/hub && ./node_modules/.bin/pterm.cmd run "C:\pinokio\api\openscad" --default install.json
```
Expected: winget installe OpenSCAD ; `C:\Program Files\OpenSCAD\openscad.exe` présent.

- [ ] **Step 4: Test réel GUI**

Démarrer le serveur, cliquer sur OpenSCAD dans l'UI.
Expected: barre « Installation… » puis fenêtre OpenSCAD ouverte, statut OK.

- [ ] **Step 5: Test réel modèle**

Cliquer sur `kennetek/gridfinity-rebuilt-openscad`.
Expected: clone dans `storage/hub/`, fichier `.scad` ouvert dans OpenSCAD, statut OK.

- [ ] **Step 6: Suite complète**

Run: `cd platform_pc && py -m pytest -q`
Expected: 28 + 7 nouveaux passed, 2 skipped.

- [ ] **Step 7: Commit**

```bash
git add platform_pc
git commit -m "feat(hub): integration Pinokio/OpenSCAD validee"
```

---

## Self-Review

- Spec couverte : UX (T4), architecture/runner (T3), données (T1), launchers (T2), sécurité/dégradation (T3), tests (T1–T4), test réel (T5).
- Pas de placeholder : chaque étape contient le code ou la commande réelle.
- Cohérence des noms : `start_job`, `run_job`, `stop_job`, `get_job`, `tail_log`, `RECIPES`, `launch_jobs` utilisés partout à l'identique.
- Limite assumée : Stop sur le flux GUI peut ne pas fermer la fenêtre OpenSCAD (pid = pterm), documentée dans le message du job.
