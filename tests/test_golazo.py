import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.providers import GOLAZO_NAME, GOLAZO_PAGE, parse_golazo

MASTER = "https://dai.google.com/linear/hls/event/demo_Id-2/master.m3u8?test=live"


def metadata(url, channel=GOLAZO_NAME):
    video = {
        "@type": "VideoObject",
        "productionCompany": {"name": channel},
        "contentUrl": url,
    }
    return f'<script type="application/ld+json">{json.dumps(video)}</script>'


@pytest.mark.parametrize(
    "url",
    [
        "https://dai.google.com.other.example/linear/hls/event/test/master.m3u8",
        "https://127.0.0.1/linear/hls/event/test/master.m3u8",
        "https://dai.google.com/clips/master.m3u8",
        MASTER.replace("https:", "http:"),
        None,
    ],
)
def test_channel_rejects_other_hosts_clips_and_unrelated_metadata(url):
    with pytest.raises(ValueError):
        parse_golazo(metadata(MASTER, "Another channel") + metadata(url))


def test_channel_works_without_fixtures_or_browser_and_uses_the_relay(monkeypatch):
    monkeypatch.setenv("MATCHDAY_AUTH_ENABLED", "false")
    calls = []

    async def no_fixtures():
        pytest.fail("A channel should never wait for match listings")

    async def page(client, url, as_json):
        assert url == GOLAZO_PAGE and not as_json
        calls.append(url)
        return '<script type="application/ld+json">bad json</script>' + metadata(MASTER)

    async def playlist(client, url, headers):
        assert url == MASTER and headers == {}
        calls.append(url)
        return b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nvideo.m3u8\n", url, 200, {}

    monkeypatch.setattr("app.media.fetch", page)
    monkeypatch.setattr("app.media.read_public", playlist)
    with TestClient(app) as client:
        monkeypatch.setattr(app.state.catalog, "listing", no_fixtures)
        path = "/api/matches/golazo"
        assert client.get(path + "/streams").json()["streams"][0]["id"] == "live"
        assert client.post(path + "/play/live").status_code == 403
        client.headers["X-Matchday-Request"] = "1"
        assert client.post(path + "/play/unknown").status_code == 404
        assert not calls
        result = client.post(path + "/play/live")
        assert result.status_code == 200
        assert result.json()["url"].startswith("/api/media/")
        assert "playback_settings" in result.json()
        assert MASTER not in result.text
        assert calls == [GOLAZO_PAGE, MASTER]
        assert app.state.media.browser is None


@pytest.mark.parametrize("timeout", [False, True])
def test_channel_failure_keeps_player_error_actionable(monkeypatch, timeout):
    monkeypatch.setenv("MATCHDAY_AUTH_ENABLED", "false")

    async def unavailable(*args, **kwargs):
        if timeout:
            raise httpx.ReadTimeout("Timed out")
        return "<html>Unavailable</html>"

    monkeypatch.setattr("app.media.fetch", unavailable)
    with TestClient(app) as client:
        result = client.post("/api/matches/golazo/play/live", headers={"X-Matchday-Request": "1"})
        assert result.status_code == 502
        assert "visit CBS Sports" in result.json()["detail"]
