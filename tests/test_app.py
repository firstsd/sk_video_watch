import httpx
from fastapi.testclient import TestClient

from app.main import Catalog, app
from app.providers import AK47_FEEDS


def test_pages_and_unknown_match_are_handled_without_live_network(monkeypatch):
    monkeypatch.setenv("MATCHDAY_AUTH_ENABLED", "true")
    monkeypatch.setenv("MATCHDAY_USERNAME", "test-viewer")
    monkeypatch.setenv("MATCHDAY_PASSWORD", "test-password-only")

    def handler(request):
        assert "authorization" not in request.headers
        if request.url.host == "api.ppv.st":
            return httpx.Response(200, json={"success": True, "streams": []})
        if request.url.host == "streamfree.top":
            return httpx.Response(200, json={"streams": []})
        if request.url.host == "dlstreams.pk":
            return httpx.Response(200, text='<div class="schedule__day"></div>')
        assert str(request.url) in AK47_FEEDS
        return httpx.Response(200, text="#EXTM3U\n")

    with TestClient(app) as client:
        client.auth = ("test-viewer", "test-password-only")
        client.headers["X-Matchday-Request"] = "1"
        app.state.catalog = Catalog(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        response = client.get("/")
        assert response.status_code == 200
        assert "Matchday" in response.text
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert "frame-src 'none'" in response.headers["content-security-policy"]
        assert client.get("/static/app.js").status_code == 200
        health = client.get("/api/health")
        assert health.json() == {"status": "ok"}
        assert health.headers["cache-control"] == "no-store"
        listing = client.get("/api/matches").json()
        assert listing["matches"] == []
        assert [p["id"] for p in listing["providers"]] == [
            "ak47live",
            "streamfree",
            "ppv",
            "daddylive",
        ]
        assert all(p["error"] is None for p in listing["providers"])
        assert client.get("/api/matches/not-a-real-match/streams").status_code == 404
        assert client.post("/api/matches/not-a-real-match/play/made-up-source").status_code == 404
        assert client.get("/api/media/made-up-session/made-up-resource").status_code == 410
