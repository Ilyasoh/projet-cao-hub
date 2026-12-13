import json

import pytest

import agent


def test_parse_step_accepts_tool_and_final():
    tool = agent.parse_step('{"action": "get_stats", "args": {}}')
    assert tool["action"] == "get_stats"
    final = agent.parse_step('{"action": "final", "text": "Bonjour"}')
    assert final["text"] == "Bonjour"


def test_parse_step_strips_code_fences():
    step = agent.parse_step('```json\n{"action": "final", "text": "ok"}\n```')
    assert step["action"] == "final"


def test_parse_step_rejects_garbage():
    with pytest.raises(ValueError):
        agent.parse_step("je ne sais pas")


def test_run_agent_executes_tool_then_final(monkeypatch):
    calls = []

    def fake_stats(args):
        calls.append(args)
        return {"repos": 141}

    monkeypatch.setitem(agent.TOOLS, "get_stats", fake_stats)

    replies = iter([
        json.dumps({"action": "get_stats", "args": {}}),
        json.dumps({"action": "final", "text": "141 repos au catalogue."}),
    ])

    result = agent.run_agent("combien de repos ?", llm=lambda messages: next(replies))

    assert result["reply"] == "141 repos au catalogue."
    assert result["actions"][0]["action"] == "get_stats"
    assert calls == [{}]


def test_run_agent_unknown_tool_feeds_error_back(monkeypatch):
    seen = []

    def llm(messages):
        seen.append(json.dumps(messages[-1], ensure_ascii=False))
        if len(seen) == 1:
            return json.dumps({"action": "rm_rf", "args": {}})
        return json.dumps({"action": "final", "text": "outil inconnu"})

    result = agent.run_agent("test", llm=llm)

    assert result["reply"] == "outil inconnu"
    assert "inconnu" in seen[1]


def test_draw_rectangle_posts_to_freecad(monkeypatch):
    posted = {}

    def fake_http(method, path, json_body=None):
        posted["method"], posted["path"], posted["body"] = method, path, json_body
        return {"document": "rect.FCStd", "opened": True}

    monkeypatch.setattr(agent, "http_json", fake_http)
    result = agent.draw_rectangle({"length": 100, "width": 50})

    assert posted["method"] == "POST"
    assert posted["path"] == "/api/freecad/draw"
    assert posted["body"]["length"] == 100
    assert posted["body"]["width"] == 50
    assert posted["body"]["open"] is True
    assert result["opened"] is True


def test_launch_repo_picks_best_match(monkeypatch):
    posted = {}

    def fake_http(method, path, json_body=None):
        if method == "GET" and path.startswith("/api/repos"):
            return [
                {"id": 4, "full_name": "pascalorg/editor", "launchable": True},
                {"id": 1, "full_name": "FreeCAD/FreeCAD", "launchable": True},
            ]
        if method == "POST" and path == "/api/repos/1/launch":
            posted["id"] = 1
            return {"job_id": 42}
        raise AssertionError(path)

    monkeypatch.setattr(agent, "http_json", fake_http)
    result = agent.launch_repo({"name": "FreeCAD"})

    assert posted == {"id": 1}
    assert result["job_id"] == 42


def test_agent_chat_endpoint(client, monkeypatch):
    monkeypatch.setattr(agent, "run_agent", lambda message, history=None: {
        "reply": "141 repos dont 102 lançables.",
        "actions": [{"action": "get_stats", "args": {}, "result": {"repos": 141}}],
    })
    r = client.post("/api/agent/chat", json={"message": "combien de repos ?"})
    assert r.status_code == 200
    body = r.json()
    assert "102" in body["reply"]
    assert body["actions"][0]["action"] == "get_stats"


def test_agent_info_endpoint(client):
    r = client.get("/api/agent/info")
    assert r.status_code == 200
    body = r.json()
    assert body["provider"] in ("ollama", "openai")
    assert body["model"]


def test_agent_page(client):
    r = client.get("/agent")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "Agent" in r.text
    assert "/api/agent/chat" in r.text
