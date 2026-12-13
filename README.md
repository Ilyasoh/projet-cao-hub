# Projet CAO — Hub local type CATIA (Windows)

Plateforme locale 100 % hors-ligne (FastAPI + SQLite) qui réunit :
un **hub de 141 dépôts CAO/ingénierie** lançables en 1 clic, un **noyau CAO**
paramétrique, un **PLM** et des outils d'ingénierie.

## Ce que fait la plateforme

- **Hub 1-clic** : 102 des 141 repos se lancent depuis l'interface (GUI, web,
  CLI, modèles). Les 39 autres sont refusés avec un motif vérifié et une
  condition de déverrouillage — rien n'est promis sans preuve.
- **Tableau de bord** (`/dashboard`) : sépare « fonctionne en 1 clic » et
  « demande une installation / configuration ».
- **CAO** : pièces paramétriques (build123d/OCCT), export STEP/STL/GLB,
  import STEP/STL/DXF/FCStd, assemblages, mise en plan PDF, visionneuse
  Three.js locale (mesure, coupe Z).
- **PLM** : projets, pièces, révisions avec diff, BOM multi-niveaux
  (explosion, export/import CSV, where-used), demandes de changement,
  documents, journal d'audit.
- **Ingénierie** : FEM/CFD en jobs d'arrière-plan (selon solveurs installés),
  import DBC (CAN), import KiCad (ECAD), assistant IA à validation tracée,
  macros JSON + CLI.
- **Agent local** (`/agent`) : chat en français qui agit réellement — cherche et
  lance un repo, crée projet/pièce, génère un STEP, **dessine un rectangle
  dans FreeCAD et l'ouvre**, lit le PLM, exécute une macro. Moteur Ollama
  local par défaut, API OpenAI optionnelle.
- **Qualité** : 90 tests passés, 2 skippés (pytest).

## Installation (Windows, sans droits admin)

Depuis la page **Releases** :

1. **Installateur** : télécharger `ProjetCAO_Setup.exe`, l'exécuter.
   Installation per-user dans `%LOCALAPPDATA%\ProjetCAO`.
   Si SmartScreen s'affiche : *Informations complémentaires* →
   *Exécuter quand même* (exécutable non signé).
2. **Portable** : télécharger `ProjetCAO_portable.zip`, dézipper, lancer
   `Demarrer.bat`.
3. Lancer ensuite via le raccourci **Projet CAO** (Bureau / menu Démarrer)
   ou `Demarrer.bat`, puis ouvrir <http://127.0.0.1:8765>.

La base livrée est seedée : catalogue seul, sans données personnelles.

### Empreintes SHA-256 (v0.3.1)

| Fichier | SHA-256 |
|---|---|
| `ProjetCAO_Setup.exe` | `bc23a5f5f1496370ff09d452b329d4a8da8dae65956a6790ecb3abed5be85e2f` |
| `ProjetCAO_portable.zip` | `a62cd7abeb094fba001deb7064132b31445508153855c645af5e4d0abd9d1e34` |

## Utilisation

- <http://127.0.0.1:8765> — plateforme (visionneuse, bibliothèque, projets)
- <http://127.0.0.1:8765/dashboard> — tableau de bord 102 / 39
- <http://127.0.0.1:8765/agent> — agent local (actions réelles, journal des outils)
- <http://127.0.0.1:8765/docs> — API complète (BOM, révisions, IA, macros…)

## Agent local (optionnel)

L'agent nécessite un moteur LLM **local** (aucune donnée envoyée) ou une clé API.

- **Ollama (recommandé)** : `ollama pull qwen3.5:9b-32k` puis laisser Ollama
  tourner. Le hub détecte le modèle et affiche « Local : ollama / … » sur
  `/agent`. Variables : `AGENT_MODEL` (défaut `qwen3.5:9b-32k`),
  `AGENT_OLLAMA_URL` (défaut `http://127.0.0.1:11434`).
- **API cloud (option)** : `AGENT_PROVIDER=openai`, `OPENAI_API_KEY=…`,
  `AGENT_MODEL=gpt-4o-mini` (ou `OPENAI_BASE_URL` pour un compatible).
  Dans ce mode les messages quittent le PC.

Outils exposés à l'agent (liste blanche, appels HTTP internes uniquement) :
stats, recherche/lancement de repo, projets, pièces, génération CAO, macros,
BOM, where-used, et **dessin FreeCAD** (`draw_rectangle` : crée une esquisse
et l'ouvre dans FreeCAD s'il est installé). Aucun accès shell.

## Limites assumées

- Le hub écoute **127.0.0.1 uniquement** : pas d'accès depuis une autre
  machine sans changer le binding et le pare-feu.
- Internet requis pour cloner les dépôts GitHub (cache dans `storage/`).
- Les outils hôte (FreeCAD, AutoCAD, SolidWorks, Node.js, CalculiX,
  OpenFOAM…) ne sont pas embarqués : le hub les détecte et le signale.
- 39 repos ne sont pas lançables en 1 clic (motifs vérifiés affichés).
- L'exécutable n'est pas signé.

## Développement

```bash
cd platform_pc
pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8765
python -m pytest        # 90 passed, 2 skipped
```

Reconstruction des livrables : `python tools/make_dist.py --build` puis
`tools/build_installer.bat` (Inno Setup per-user).

## Données

`master.db`, `storage/`, `dist/`, `logs/` sont exclus de Git. La base
livrée contient uniquement le catalogue (repos + catégories) ; les projets
et fichiers CAO restent en local chez chaque utilisateur.
