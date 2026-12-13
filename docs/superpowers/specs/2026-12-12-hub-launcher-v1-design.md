# Lancement 1-clic des repos — Design v1 (OpenSCAD + modèles)

Date : 2026-12-12
Statut : validé (l'utilisateur a demandé de continuer après présentation du design)

## Objectif

Depuis la bibliothèque de repos de la plateforme, un clic sur une ligne lance réellement
l'outil : première fois installation + démarrage, ensuite démarrage direct. v1 = parcours
OpenSCAD (GUI) + ouverture de modèles OpenSCAD du catalogue (repos « data »).

## Décisions

- Architecture **hybride** choisie par l'utilisateur : GUI lourdes via Pinokio, web/CLI/lib via
  runner natif. v1 n'implémente que le parcours OpenSCAD.
- L'app démarre Pinokio si nécessaire et le pilote via `pterm` (installé localement, pas global).
- Repli natif (winget + lancement direct) si Pinokio/pterm échoue, tracé dans le log du job.
- Aucune commande utilisateur : seules des recettes curées et versionnées sont exécutées.
- Seuls les repos avec recette sont lançables ; les autres répondent « pas encore de recette ».

## Contraintes machine

- C: 7 Go libres → OpenSCAD ~150 Mo + clones limités ; refus si < 1 Go libre.
- Windows 11, winget 1.30, Node 24.14, Python 3.14 (`py`), Pinokio 8.3.7 installé
  (`%LOCALAPPDATA%\Programs\Pinokio\Pinokio.exe`), `pterm` absent.
- Serveur toujours lié à 127.0.0.1.

## UX

- Ligne de repo cliquable → `POST /api/repos/{id}/launch`.
- Le lien GitHub devient une petite icône ↗ (n'ouvre plus au clic sur la ligne).
- Barre de lancement en bas : repo, statut, log défilant (poll 1 s), boutons Arrêter / Fermer.
- Statuts : queued → installing → starting → running/succeeded → failed/stopped.
- Repo sans recette : message clair, pas de faux lancement.

## Architecture

Nouveau module `platform_pc/hub_launcher.py` :

- `RECIPES` : dict `full_name -> {kind, entry?, app?}` (recettes curées).
- `start_job(repo_id, repo, db_path, storage)` : crée le job, lance un thread daemon.
- `run_job(job_id, ...)` : exécute la recette, écrit `storage/launches/<job_id>.log`, met à jour
  `launch_jobs` (statut, pid, message).
- `ensure_pinokio()` : démarre `Pinokio.exe` si le control plane `127.0.0.1:42000` ne répond pas,
  attend jusqu'à 30 s.
- `ensure_pterm()` : utilise `platform_pc/hub/node_modules/.bin/pterm.cmd` ; si absent, tente
  `npm install` dans `platform_pc/hub` (une fois).
- `ensure_launcher_files()` : copie `platform_pc/hub/launchers/openscad/` vers
  `%PINOKIO_HOME%\api\openscad` (défaut `C:\pinokio\api\openscad`).
- `openscad_exe()` : détecte `openscad.exe` (Program Files, LocalAppData).
- `clone_repo()` : `git clone --depth 1` vers `storage/hub/<id>_<slug>` ; refuse si `size_kb`
  dépasse 150 000 ou si l'URL n'est pas `https://github.com/`.
- Mode `PROJET_CAO_LAUNCH_DRY_RUN=1` : aucune action système, log simulé, succès.

### Flux GUI (OpenSCAD)

1. Vérifier disque ≥ 1 Go.
2. `ensure_pinokio()` → `ensure_pterm()` → `ensure_launcher_files()`.
3. Si `openscad_exe()` absent : `pterm run <api\openscad> --default install.json`.
4. `pterm run <api\openscad> --default start.json`.
5. Statut `succeeded` (application ouverte).

### Flux data (modèle OpenSCAD)

1. Vérifier disque.
2. `clone_repo()` si absent.
3. Choisir le `.scad` : entrée de recette si présente, sinon premier `.scad` (racine puis récursif).
4. S'assurer qu'OpenSCAD est installé (réutilise le flux GUI sans start).
5. `Popen([openscad_exe, fichier])` détaché → `succeeded`.

## Données

Table `launch_jobs` (créée dans `ensure_platform_tables`) :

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

## API

- `POST /api/repos/{repo_id}/launch` → 202 `{job_id, status}` ; 404 repo inconnu ;
  409 « Aucune recette de lancement pour ce repo ».
- `GET /api/launch/jobs/{job_id}` → job + `log_tail` (200 dernières lignes) ; 404 inconnu.
- `POST /api/launch/jobs/{job_id}/stop` → tue l'arbre de processus du pid, statut `stopped` ;
  409 si déjà terminé.

## Launchers Pinokio (versionnés)

`platform_pc/hub/launchers/openscad/` :

- `pinokio.json` (titre, description, liens)
- `pinokio.js` (menu Install/Start, format v7)
- `install.json` : winget `OpenSCAD.OpenSCAD` + vérification
- `start.json` : lancement `openscad.exe` via PowerShell (Start-Process)
- `update.json` : `winget upgrade`

## Sécurité / robustesse

- URL de clone forcée sur `https://github.com/` + repo existant en base.
- Aucun argument utilisateur dans les commandes ; entrées de recettes fixes.
- Refus si espace disque insuffisant ; refus si dépôt > 150 Mo.
- Échec = statut `failed` + message + log ; jamais de succès simulé hors dry-run.
- Repli natif winget documenté dans le log si Pinokio/pterm indisponible.

## Tests

- `tests/test_hub_launcher.py` :
  - recettes cohérentes avec la base (repo existant, type correspondant) ;
  - JSON des launchers valides et clés requises ;
  - API : 404 / 409 / 202, statut et log en dry-run, stop refusé après succès.
- Suite complète : `py -m pytest` (attendu 28 + nouveaux, 2 skips FEM/CFD).
- Test réel (hors pytest) : démarrage Pinokio, `npm install pterm`, installation OpenSCAD,
  clic OpenSCAD → fenêtre ouverte ; clic gridfinity → modèle ouvert.

## Hors v1

- Les 138 autres repos (recettes à ajouter par lot).
- Web/CLI/lib natifs, MCP, plugins.
- Mise à jour/désinstallation depuis l'UI.
