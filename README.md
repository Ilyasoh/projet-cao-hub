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
- **Qualité** : 75 tests passés, 2 skippés (pytest).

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

### Empreintes SHA-256 (v0.2.0)

| Fichier | SHA-256 |
|---|---|
| `ProjetCAO_Setup.exe` | `77f70aa515bf4319339b677c74b0653fc715f724a9f101990bb419695f72838f` |
| `ProjetCAO_portable.zip` | `2d0b7edb5863efdf07a8df7c9ca226a42be944554df0cfe51f21a013d0ee3336` |

## Utilisation

- <http://127.0.0.1:8765> — plateforme (visionneuse, bibliothèque, projets)
- <http://127.0.0.1:8765/dashboard> — tableau de bord 102 / 39
- <http://127.0.0.1:8765/docs> — API complète (BOM, révisions, IA, macros…)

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
python -m pytest        # 75 passed, 2 skipped
```

Reconstruction des livrables : `python tools/make_dist.py --build` puis
`tools/build_installer.bat` (Inno Setup per-user).

## Données

`master.db`, `storage/`, `dist/`, `logs/` sont exclus de Git. La base
livrée contient uniquement le catalogue (repos + catégories) ; les projets
et fichiers CAO restent en local chez chaque utilisateur.
