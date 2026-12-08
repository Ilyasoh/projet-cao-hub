PLATEFORME PC TYPE CATIA - ETAPE 1 (socle)
==========================================

CE QUI EST EN PLACE
- app.py        : serveur local FastAPI + SQLite (master.db a la racine de Projet_CAO)
- static/       : interface type CATIA (modules a gauche, viewport au centre,
                  projets/pieces/import a droite, bibliotheque des 141 repos en bas)
- demarrage     : toutes les donnees vont dans master.db (projets, pieces, documents)
- fichiers CAO importes : stockes dans Projet_CAO\storage\projects\<id>\ avec SHA-256 en base

DEMARRAGE SUR CE PC (Windows)
1. Double-clic sur Demarrer_Projet_CAO.bat
   (il installe fastapi/uvicorn si besoin, puis demarre le serveur)
2. Le navigateur s'ouvre sur http://127.0.0.1:8765
3. Pour arreter : ferme la fenetre noire du serveur.

DEV (WSL/Linux)
  cd Projet_CAO/platform_pc
  python3 -m uvicorn app:app --host 127.0.0.1 --port 8765

API PRINCIPALES
  GET  /api/health
  GET  /api/stats
  GET  /api/categories
  GET  /api/repos?category=A&search=freecad
  GET/POST /api/projects
  GET/POST /api/projects/{id}/parts
  GET  /api/projects/{id}/documents
  POST /api/projects/{id}/upload   (fichier STEP/STL/DXF/FCStd/PDF...)

ETAPE 2 (prochaine)
Noyau CAD reel : installer build123d/OCCT (ou FreeCAD headless), generer une vraie
piece parametrique, l'exporter en STEP, et l'afficher dans la viewport.
