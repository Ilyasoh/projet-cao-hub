"""Agent local : boucle LLM (Ollama par defaut, API OpenAI optionnelle) + outils du hub.

L'agent ne fait que des appels HTTP vers les endpoints du hub (127.0.0.1).
Aucun shell, aucune URL arbitraire : liste d'outils blanche.
"""
import json
import os
import uuid
from urllib.parse import quote

import httpx
from fastapi import HTTPException
from pydantic import BaseModel

PORT = os.environ.get("PROJET_CAO_PORT", "8765")
BASE_URL = f"http://127.0.0.1:{PORT}"
OLLAMA_URL = os.environ.get("AGENT_OLLAMA_URL", "http://127.0.0.1:11434")

SYSTEM_PROMPT = """Tu es l'agent du hub CAO local. Tu reponds en francais, de facon concise.
Tu disposes d'outils qui agissent sur le hub via son API locale.

A chaque etape, reponds UNIQUEMENT par un objet JSON, sans texte autour :
- pour utiliser un outil : {"action": "<outil>", "args": {...}}
- pour repondre a l'utilisateur : {"action": "final", "text": "..."}

Outils (args) :
- get_stats {} : statistiques du catalogue et de la base.
- search_repos {"query": "...", "launchable_only": true|false} : recherche des repos.
- launch_repo {"name": "..."} : lance un repo en 1 clic (le meilleur match).
- list_projects {} : projets CAO existants.
- create_project {"name": "..."} : cree un projet.
- create_part {"project": "nom ou id", "name": "..."} : ajoute une piece.
- generate_part {"project": "...", "part_name": "...", "prompt": "..."} : genere un STEP/STL via le flux CAO.
- draw_rectangle {"length": 80, "width": 40, "name": "...", "open": true} : dessine un rectangle dans FreeCAD et l'ouvre.
- list_macros {} : macros disponibles.
- run_macro {"project": "...", "macro": "...", "params": {}} : execute une macro PLM.
- bom_explosion {"project": "..."} : explosion BOM multi-niveaux.
- where_used {"part_id": N} : ou la piece est utilisee.

Regles : une action par etape, attends le resultat avant la suivante.
Dessin FreeCAD : seul le rectangle est supporte ; pour une autre forme, dis-le clairement.
N'invente jamais un resultat ; si un outil echoue, corrige ou explique.
Termine toujours par {"action": "final", ...}."""


def _timeout(seconds):
    # trust_env=False : les appels locaux (hub, Ollama) ignorent les proxies systeme
    # (NO_PROXY avec [::1] fait echouer le parseur httpx sur certains PC).
    return httpx.Client(timeout=seconds, trust_env=False)


def http_json(method, path, json_body=None):
    with _timeout(90) as client:
        r = client.request(method, BASE_URL + path, json=json_body)
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except Exception:
            detail = r.text
        raise RuntimeError(f"{path} -> {r.status_code}: {detail}")
    return r.json()


def _compact_repo(r):
    intg = r.get("integration") or {}
    return {
        "id": r.get("id"),
        "full_name": r.get("full_name"),
        "launchable": r.get("launchable"),
        "kind": r.get("runnable_kind"),
        "block_reason": r.get("block_reason"),
        "unlock": intg.get("unlock"),
    }


def get_stats(args):
    return http_json("GET", "/api/stats")


def search_repos(args):
    query = str(args.get("query") or "").strip()
    path = "/api/repos?limit=500"
    if query:
        path += "&search=" + quote(query)
    rows = http_json("GET", path)
    if args.get("launchable_only"):
        rows = [r for r in rows if r.get("launchable")]
    return {"count": len(rows), "repos": [_compact_repo(r) for r in rows[:15]]}


def _find_repo(name):
    rows = http_json("GET", "/api/repos?limit=500&search=" + quote(name))
    if not rows:
        raise RuntimeError(f"aucun repo ne correspond a '{name}'")
    wanted = name.strip().lower()

    def score(r):
        full = (r.get("full_name") or "").lower()
        short = full.split("/")[-1]
        rank = 3 if full == wanted else (
            2 if short == wanted else (
                1 if wanted in full else 0))
        return (rank, 1 if r.get("launchable") else 0)

    return max(rows, key=score)


def launch_repo(args):
    repo = _find_repo(str(args.get("name") or ""))
    if not repo.get("launchable"):
        raise RuntimeError(
            f"{repo['full_name']} n'est pas lançable en 1 clic : {repo.get('block_reason')}")
    job = http_json("POST", f"/api/repos/{repo['id']}/launch")
    return {"repo": repo["full_name"], "job_id": job.get("job_id"),
            "status": "lancement demarre"}


def _project_id(args):
    pid = args.get("project_id")
    needle = str(args.get("project") or "").strip()
    projects = http_json("GET", "/api/projects")
    if pid:
        for p in projects:
            if p["id"] == int(pid):
                return p["id"], p["name"]
        raise RuntimeError(f"projet {pid} introuvable")
    if needle:
        lowered = needle.lower()
        for p in projects:
            if p["name"].lower() == lowered:
                return p["id"], p["name"]
        for p in projects:
            if lowered in p["name"].lower():
                return p["id"], p["name"]
    raise RuntimeError(f"projet '{needle}' introuvable")


def list_projects(args):
    rows = http_json("GET", "/api/projects")
    return {"projects": [{"id": p["id"], "name": p["name"],
                          "parts": p.get("parts_count", 0),
                          "documents": p.get("documents_count", 0)} for p in rows]}


def create_project(args):
    name = str(args.get("name") or "").strip()
    if not name:
        raise RuntimeError("nom de projet vide")
    project = http_json("POST", "/api/projects", {"name": name})
    return {"project_id": project["id"], "name": project["name"]}


def create_part(args):
    pid, pname = _project_id(args)
    name = str(args.get("name") or "").strip()
    if not name:
        raise RuntimeError("nom de piece vide")
    part = http_json("POST", f"/api/projects/{pid}/parts", {"name": name, "parameters": {}})
    return {"part_id": part.get("id"), "name": part.get("name"), "project": pname}


def generate_part(args):
    pid, pname = _project_id(args)
    part_name = str(args.get("part_name") or "piece").strip()
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        raise RuntimeError("description vide")
    proposal = http_json("POST", f"/api/projects/{pid}/ai/propose", {"prompt": prompt})
    result = http_json(
        "POST", f"/api/ai/proposals/{proposal['id']}/execute?part_name={quote(part_name)}")
    return {"project": pname, "part": part_name, "proposal_id": proposal["id"],
            "result": result}


def draw_rectangle(args):
    body = {
        "length": float(args.get("length") or 80),
        "width": float(args.get("width") or 40),
        "name": str(args.get("name") or ""),
        "open": bool(args.get("open", True)),
    }
    return http_json("POST", "/api/freecad/draw", body)


def list_macros(args):
    return http_json("GET", "/api/macros")


def run_macro(args):
    pid, pname = _project_id(args)
    macro = str(args.get("macro") or "").strip()
    if not macro:
        raise RuntimeError("nom de macro vide")
    result = http_json("POST", "/api/macros/run",
                       {"project_id": pid, "name": macro, "params": args.get("params") or {}})
    return {"project": pname, "macro": macro, "result": result}


def bom_explosion(args):
    pid, pname = _project_id(args)
    nodes = http_json("GET", f"/api/projects/{pid}/bom/explosion")
    return {"project": pname, "count": nodes.get("count"), "nodes": nodes.get("nodes", [])[:50]}


def where_used(args):
    part_id = args.get("part_id")
    if not part_id:
        raise RuntimeError("part_id requis")
    rows = http_json("GET", f"/api/parts/{int(part_id)}/where-used")
    return {"part_id": int(part_id), "used_in": rows[:30] if isinstance(rows, list) else rows}


TOOLS = {
    "get_stats": get_stats,
    "search_repos": search_repos,
    "launch_repo": launch_repo,
    "list_projects": list_projects,
    "create_project": create_project,
    "create_part": create_part,
    "generate_part": generate_part,
    "draw_rectangle": draw_rectangle,
    "list_macros": list_macros,
    "run_macro": run_macro,
    "bom_explosion": bom_explosion,
    "where_used": where_used,
}


def parse_step(text):
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
        raw = raw.strip()
    try:
        step = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON invalide: {exc}") from exc
    if not isinstance(step, dict) or not step.get("action"):
        raise ValueError("objet JSON sans champ 'action'")
    if step["action"] == "final" and not str(step.get("text") or "").strip():
        raise ValueError("final sans texte")
    return step


def _truncate(value, limit=2000):
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return value
    return {"truncated": text[:limit]}


def chat_llm(messages):
    provider = os.environ.get("AGENT_PROVIDER", "ollama").lower()
    if provider == "openai":
        key = os.environ.get("OPENAI_API_KEY", "")
        if not key:
            raise RuntimeError("AGENT_PROVIDER=openai mais OPENAI_API_KEY absente")
        base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        model = os.environ.get("AGENT_MODEL", "gpt-4o-mini")
        payload = {"model": model, "messages": messages, "temperature": 0.2,
                   "response_format": {"type": "json_object"}}
        with _timeout(120) as client:
            r = client.post(base + "/chat/completions", json=payload,
                            headers={"Authorization": f"Bearer {key}"})
        if r.status_code >= 400:
            raise RuntimeError(f"API OpenAI -> {r.status_code}: {r.text[:300]}")
        return r.json()["choices"][0]["message"]["content"]
    model = os.environ.get("AGENT_MODEL", "qwen3.5:9b-32k")
    payload = {"model": model, "messages": messages, "stream": False,
               "format": "json", "options": {"temperature": 0.2}}
    with _timeout(180) as client:
        r = client.post(OLLAMA_URL + "/api/chat", json=payload)
    if r.status_code >= 400:
        raise RuntimeError(f"Ollama -> {r.status_code}: {r.text[:300]}")
    return r.json()["message"]["content"]


def run_agent(message, llm=None, history=None, max_steps=6):
    llm = llm or chat_llm
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(history or [])
    messages.append({"role": "user", "content": message})
    actions = []
    retries = 0
    for _ in range(max_steps):
        raw = llm(messages)
        try:
            step = parse_step(raw)
        except ValueError as exc:
            retries += 1
            if retries > 2:
                return {"reply": f"Reponse du modele invalide apres plusieurs essais ({exc}).",
                        "actions": actions}
            messages.append({"role": "assistant", "content": raw})
            messages.append({"role": "user", "content":
                             "Reponds UNIQUEMENT avec un objet JSON valide, une action par etape."})
            continue
        retries = 0
        if step["action"] == "final":
            return {"reply": step["text"], "actions": actions}
        fn = TOOLS.get(step["action"])
        args = step.get("args") or {}
        if fn is None:
            result = {"error": f"Outil inconnu: {step['action']}"}
        else:
            try:
                result = fn(args)
            except Exception as exc:
                result = {"error": str(exc)}
        actions.append({"action": step["action"], "args": args, "result": _truncate(result)})
        messages.append({"role": "assistant", "content": raw})
        messages.append({"role": "user", "content":
                         "[resultat outil] " + json.dumps(result, ensure_ascii=False, default=str)[:3000]})
    return {"reply": "Limite d'etapes atteinte : reformule ou decoupe la demande.",
            "actions": actions}


class AgentChatIn(BaseModel):
    message: str
    session_id: str = "default"


SESSIONS = {}


def register_routes(app):
    @app.get("/api/agent/info")
    def agent_info():
        provider = os.environ.get("AGENT_PROVIDER", "ollama").lower()
        if provider == "openai":
            model = os.environ.get("AGENT_MODEL", "gpt-4o-mini")
            available = bool(os.environ.get("OPENAI_API_KEY"))
            return {"provider": provider, "model": model, "available": available}
        model = os.environ.get("AGENT_MODEL", "qwen3.5:9b-32k")
        available = False
        try:
            with _timeout(3) as client:
                tags = client.get(OLLAMA_URL + "/api/tags").json()
            available = any(m.get("name") == model for m in tags.get("models", []))
        except Exception:
            available = False
        return {"provider": "ollama", "model": model, "available": available}

    @app.post("/api/agent/chat")
    def agent_chat(body: AgentChatIn):
        message = body.message.strip()
        if not message:
            raise HTTPException(422, "Message vide")
        history = SESSIONS.get(body.session_id, [])
        try:
            result = run_agent(message, history=history)
        except Exception as exc:
            raise HTTPException(503, f"Moteur LLM indisponible: {exc}")
        stored = SESSIONS.setdefault(body.session_id, [])
        stored.extend([
            {"role": "user", "content": message},
            {"role": "assistant", "content": result["reply"]},
        ])
        SESSIONS[body.session_id] = stored[-12:]
        return result

    @app.post("/api/agent/reset")
    def agent_reset(body: AgentChatIn):
        SESSIONS.pop(body.session_id, None)
        return {"reset": True}
