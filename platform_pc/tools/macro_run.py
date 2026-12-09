#!/usr/bin/env python3
"""Lance une macro de la plateforme via l'API locale (serveur sur 127.0.0.1:8765).

Exemple:
  python tools/macro_run.py dossier_fournisseur --project 1
  python tools/macro_run.py fiche_piece --project 1 --param part_name=Flasque2
"""
import argparse
import json
import urllib.error
import urllib.request


def main():
    p = argparse.ArgumentParser(description="Execute une macro Projet CAO")
    p.add_argument("name", help="nom de la macro (voir GET /api/macros)")
    p.add_argument("--project", type=int, required=True, help="id du projet")
    p.add_argument("--param", action="append", default=[], metavar="CLE=VALEUR",
                   help="parametre de la macro (repetible)")
    p.add_argument("--base", default="http://127.0.0.1:8765")
    args = p.parse_args()

    params = {}
    for kv in args.param:
        key, _, value = kv.partition("=")
        params[key.strip()] = value.strip()

    body = json.dumps({"name": args.name, "project_id": args.project, "params": params}).encode()
    req = urllib.request.Request(f"{args.base}/api/macros/run", data=body,
                                headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode()[:500]
        print(json.dumps({"error": e.code, "detail": detail}, ensure_ascii=False))
        return 1
    except urllib.error.URLError as e:
        print(json.dumps({"error": "serveur injoignable", "detail": str(e.reason)}))
        return 2

    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0 if data.get("status") == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
