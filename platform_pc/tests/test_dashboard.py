def test_dashboard_page(client):
    r = client.get("/dashboard")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    html = r.text
    assert "Tableau de bord" in html
    assert "Fonctionnent en 1 clic" in html
    assert "Demandent une installation" in html
    assert "/api/repos" in html
    assert "/api/repos/" in html and "/launch" in html
