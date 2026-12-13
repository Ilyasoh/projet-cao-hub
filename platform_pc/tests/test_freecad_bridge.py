from pathlib import Path

import pytest

import freecad_bridge as fb


def test_rectangle_script_contains_geometry():
    script = fb.rectangle_script(80.0, 40.0)
    assert "Part.LineSegment" in script
    assert "80.0" in script and "40.0" in script
    compile(script, "<rectangle>", "exec")


def test_info_without_freecad(client, monkeypatch):
    monkeypatch.setattr(fb, "gui_exe", lambda: None)
    monkeypatch.setattr(fb, "cmd_exe", lambda: None)
    r = client.get("/api/freecad/info")
    assert r.status_code == 200
    assert r.json()["available"] is False


def test_draw_creates_document(client, monkeypatch):
    seen = {}

    def fake_run(cmd, script_path):
        seen["cmd"] = cmd
        seen["script"] = Path(script_path).read_text(encoding="utf-8")
        doc = Path(script_path).with_suffix(".FCStd")
        doc.write_bytes(b"freecad")
        return doc

    monkeypatch.setattr(fb, "gui_exe", lambda: Path("freecad.exe"))
    monkeypatch.setattr(fb, "cmd_exe", lambda: Path("freecadcmd.exe"))
    monkeypatch.setattr(fb, "_run_script", fake_run)

    r = client.post("/api/freecad/draw",
                    json={"name": "rect test", "length": 120, "width": 60, "open": False})
    assert r.status_code == 200
    body = r.json()
    assert body["opened"] is False
    assert Path(body["document"]).exists()
    assert "120.0" in seen["script"] and "60.0" in seen["script"]


def test_draw_requires_freecad(client, monkeypatch):
    monkeypatch.setattr(fb, "cmd_exe", lambda: None)
    r = client.post("/api/freecad/draw", json={"length": 10, "width": 10})
    assert r.status_code == 409


def test_open_rejects_outside_storage(client, monkeypatch):
    called = []
    monkeypatch.setattr(fb, "open_document", lambda p: called.append(p) or {"pid": 1})
    r = client.post("/api/freecad/open", json={"document": r"C:\Windows\notepad.exe"})
    assert r.status_code == 400
    assert called == []
