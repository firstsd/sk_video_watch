import asyncio
import socket
from contextlib import asynccontextmanager

import httpx
import pytest
from curl_cffi import CurlOpt
from fastapi import HTTPException
from starlette.requests import ClientDisconnect

from app.media import MediaService, Playback, public_address, read_browser_public, read_public


def test_hls_rewrites_variants_segments_keys_and_maps():
    playback = Playback("session", {})
    result = playback.playlist(
        """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,URI="audio/list.m3u8"
#EXT-X-KEY:METHOD=AES-128,URI="key.bin"
#EXT-X-MAP:URI="init.mp4"
#EXT-X-STREAM-INF:BANDWIDTH=2000000
variant/list.m3u8
#EXTINF:6,
chunk.ts?token=private
""",
        "https://video.example/live/main.m3u8",
    )
    assert "https://" not in result
    assert "token=private" not in result
    assert result.count("/api/media/session/") == 5
    assert "https://video.example/live/chunk.ts?token=private" in playback.resources.values()


@pytest.mark.parametrize(
    "text",
    [
        "<html>Advertisement</html>",
        '#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI="key"',
        '#EXTM3U\n#EXT-X-MAP:URI="http://127.0.0.1/key"',
        "#EXTM3U\nhttps://localhost/segment",
    ],
)
def test_unsupported_or_private_playlist_fails_closed(text):
    with pytest.raises(ValueError):
        Playback("session", {}).playlist(text, "https://video.example/main.m3u8")


def test_dns_results_must_all_be_public(monkeypatch):
    async def scenario():
        async def lookup(*args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]

        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
        with pytest.raises(ValueError):
            await public_address("https://looks-public.example/video")

    asyncio.run(scenario())


def test_relay_pins_dns_and_validates_redirects(monkeypatch):
    visited = []

    async def address(url):
        visited.append(url)
        if "internal" in url:
            raise ValueError("Private destination")
        return "93.184.215.14"

    monkeypatch.setattr("app.media.public_address", address)

    def handler(request):
        assert request.url.host == "93.184.215.14"
        assert request.headers["host"] == "video.example"
        assert request.extensions["sni_hostname"] == "video.example"
        return httpx.Response(302, headers={"location": "https://internal.example/private"})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(ValueError):
                await read_public(client, "https://video.example/main.m3u8", {})
        assert visited == ["https://video.example/main.m3u8", "https://internal.example/private"]

    asyncio.run(scenario())


def test_unknown_resources_cannot_be_used_as_an_open_proxy():
    async def scenario():
        service = MediaService()
        try:
            service.playbacks["session"] = Playback("session", {})
            with pytest.raises(HTTPException) as error:
                await service.resource("session", "https://example.com/anything")
            assert error.value.status_code == 404
        finally:
            await service.close()

    asyncio.run(scenario())


def test_relay_rejects_html_in_place_of_video(monkeypatch):
    @asynccontextmanager
    async def fake_read(*args):
        async def chunks():
            yield b"<html>Ad player</html>"

        yield (
            chunks(),
            "https://video.example/a",
            200,
            {"content-type": "text/html"},
        )

    monkeypatch.setattr("app.media.open_public", fake_read)

    async def scenario():
        service = MediaService()
        try:
            playback = Playback("session", {})
            key = playback.grant("https://video.example/a").rsplit("/", 1)[1]
            service.playbacks["session"] = playback
            with pytest.raises(HTTPException) as error:
                await service.resource("session", key)
            assert error.value.status_code == 502
        finally:
            await service.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("browser_http", [False, True])
def test_relay_forwards_video_before_the_upstream_segment_finishes(monkeypatch, browser_http):
    async def scenario():
        requested = []
        closed = []

        async def chunks():
            requested.append(1)
            yield b"a" * 128
            requested.append(2)
            yield b"b" * 128

        @asynccontextmanager
        async def opened(*args):
            try:
                yield (
                    chunks(),
                    "https://video.example/a.ts",
                    206,
                    {
                        "content-type": "video/mp2t",
                        "content-length": "256",
                        "content-range": "bytes 0-255/512",
                    },
                )
            finally:
                closed.append(True)

        monkeypatch.setattr(
            "app.media.open_browser_public" if browser_http else "app.media.open_public", opened
        )
        service = MediaService()
        playback = Playback("session", {}, browser_http=browser_http)
        key = playback.grant("https://video.example/a.ts").rsplit("/", 1)[1]
        service.playbacks[playback.id] = playback
        try:
            response = await service.resource(playback.id, key)
            assert response.status_code == 206
            assert response.headers["content-range"] == "bytes 0-255/512"
            assert response.headers["content-length"] == "256"
            assert response.headers["x-accel-buffering"] == "no"
            assert requested == [1]
            assert not closed
            assert await anext(response.body_iterator) == b"a" * 128
            assert requested == [1]  # The rest has not been downloaded yet.
            assert await anext(response.body_iterator) == b"b" * 128
            await response.aclose()
            assert closed == [True]
        finally:
            await service.close()

    asyncio.run(scenario())


def test_relay_closes_upstream_when_viewer_disconnects(monkeypatch):
    async def scenario():
        closed = []

        @asynccontextmanager
        async def opened(*args):
            async def chunks():
                yield b"video" * 30
                await asyncio.Event().wait()

            try:
                yield chunks(), "https://video.example/a.ts", 200, {}
            finally:
                closed.append(True)

        monkeypatch.setattr("app.media.open_public", opened)
        service = MediaService()
        playback = Playback("session", {})
        key = playback.grant("https://video.example/a.ts").rsplit("/", 1)[1]
        service.playbacks[playback.id] = playback
        try:
            response = await service.resource(playback.id, key)
            scope = {"type": "http", "asgi": {"spec_version": "2.4"}}

            async def receive():
                return {"type": "http.disconnect"}

            async def send(message):
                if message["type"] == "http.response.body":
                    raise OSError("Viewer disconnected")

            with pytest.raises(ClientDisconnect):
                await response(scope, receive, send)
            assert closed == [True]
        finally:
            await service.close()

    asyncio.run(scenario())


def test_relay_buffers_and_rewrites_playlists_before_responding(monkeypatch):
    async def scenario():
        closed = []

        @asynccontextmanager
        async def opened(*args):
            async def chunks():
                yield b"#EXT"
                yield b"M3U\n#EXTINF:6,\nhttps://video.example/segment.ts\n"

            try:
                yield chunks(), "https://video.example/main.m3u8", 200, {}
            finally:
                closed.append(True)

        monkeypatch.setattr("app.media.open_public", opened)
        service = MediaService()
        playback = Playback("session", {})
        key = playback.grant("https://video.example/main.m3u8").rsplit("/", 1)[1]
        service.playbacks[playback.id] = playback
        try:
            response = await service.resource(playback.id, key)
            assert response.status_code == 200
            assert response.media_type == "application/vnd.apple.mpegurl"
            assert b"https://" not in response.body
            assert b"/api/media/session/" in response.body
            assert closed == [True]
        finally:
            await service.close()

    asyncio.run(scenario())


def test_browser_relay_pins_dns_disables_proxies_and_rechecks_redirect(monkeypatch):
    seen = []

    async def address(url):
        seen.append(url)
        if "internal" in url:
            raise ValueError("Private destination")
        return "93.184.215.14"

    class Redirect:
        status_code = 302

        def __init__(self):
            self.headers = {"location": "https://internal.example/private"}

        async def aclose(self):
            pass

    class Session:
        def __init__(self, **options):
            assert options["curl_options"][CurlOpt.RESOLVE] == ["video.example:443:93.184.215.14"]
            assert options["curl_options"][CurlOpt.PROXY] == ""

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def close(self):
            pass

        async def get(self, url, **options):
            assert options["allow_redirects"] is False
            return Redirect()

    monkeypatch.setattr("app.media.public_address", address)
    monkeypatch.setattr("app.media.AsyncSession", Session)

    async def scenario():
        with pytest.raises(ValueError):
            await read_browser_public("https://video.example/main.m3u8", {})
        assert seen == ["https://video.example/main.m3u8", "https://internal.example/private"]

    asyncio.run(scenario())


def test_browser_relay_reuses_a_pinned_session_for_media_chunks(monkeypatch):
    created = []

    async def address(url):
        return "93.184.215.14"

    class Response:
        def __init__(self):
            self.status_code = 200
            self.headers = {"content-type": "video/mp2t"}

        def raise_for_status(self):
            pass

        async def aiter_content(self):
            yield b"video"

        async def aclose(self):
            pass

    class Session:
        def __init__(self, **options):
            created.append(options)

        async def get(self, url, **options):
            return Response()

        async def close(self):
            pass

    monkeypatch.setattr("app.media.public_address", address)
    monkeypatch.setattr("app.media.AsyncSession", Session)

    async def scenario():
        sessions = {}
        first = await read_browser_public("https://video.example/one.ts", {}, sessions=sessions)
        second = await read_browser_public("https://video.example/two.ts", {}, sessions=sessions)
        assert first[0] == second[0] == b"video"
        assert len(created) == 1
        assert list(sessions) == [("video.example", "93.184.215.14")]

    asyncio.run(scenario())


def test_full_browser_and_cleanup_timeout_release_discovery_lock(monkeypatch):
    original_timeout = asyncio.timeout

    class Response:
        status = 200
        url = "https://video.example/main.m3u8"
        request = None

        def __init__(self):
            self.headers = {"content-type": "application/vnd.apple.mpegurl"}

        async def body(self):
            return b"#EXTM3U\n#EXTINF:6,\nsegment.ts\n"

        async def all_headers(self):
            return {}

    response = Response()
    response.request = response

    class Page:
        def on(self, event, callback):
            self.callback = callback

        async def goto(self, *args, **kwargs):
            assert args == ("https://video.example/main.m3u8?autostart=1",)
            assert kwargs["referer"] == "https://video.example/player"
            assert kwargs["wait_until"] == "commit"
            self.callback(response)

    class Context:
        async def route(self, *args):
            pass

        async def add_init_script(self, *args):
            pass

        async def new_page(self):
            return Page()

        def on(self, *args):
            pass

        async def close(self):
            await asyncio.Event().wait()

    class Browser:
        def is_connected(self):
            return True

        async def new_context(self, **kwargs):
            return Context()

        async def close(self):
            pass

    class Launcher:
        async def launch(self, **options):
            assert options["channel"] == "chromium"
            assert options["headless"] is True
            return Browser()

    class Automation:
        def __init__(self):
            self.chromium = Launcher()

        async def stop(self):
            pass

    # Shorten cleanup's deadline while retaining the overall discovery deadline.
    monkeypatch.setattr(
        asyncio, "timeout", lambda delay: original_timeout(0.01 if delay == 3 else delay)
    )

    async def scenario():
        service = MediaService()
        service.automation = Automation()
        try:
            for _ in range(2):
                url, _ = await service.discover(
                    {
                        "url": "https://video.example/embed",
                        "discovery_url": "https://video.example/main.m3u8?autostart=1",
                        "discovery_referer": "https://video.example/player",
                    }
                )
                assert url == response.url
                assert not service.lock.locked()
        finally:
            await service.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("available", [True, False])
def test_daddylive_verifies_a_segment_before_accepting_a_playlist(monkeypatch, available):
    url = "https://video.example/master.m3u8"
    requested = []

    async def read(client, resource, headers):
        requested.append(resource)
        if resource.endswith("master.m3u8"):
            return b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nvideo.m3u8\n", resource, 200, {}
        if resource.endswith("video.m3u8"):
            return b"#EXTM3U\n#EXTINF:4,\nsegment.ts\n", resource, 200, {}
        if not available:
            req = httpx.Request("GET", resource)
            raise httpx.HTTPStatusError("Denied", request=req, response=httpx.Response(403))
        return b"\x47video", resource, 200, {"content-type": "video/MP2T"}

    async def scenario():
        service = MediaService()
        monkeypatch.setattr("app.media.read_public", read)
        try:
            if available:
                await service.verify_live_video(url, {})
            else:
                with pytest.raises(httpx.HTTPStatusError) as exc:
                    await service.verify_live_video(url, {})
                assert exc.value.response.status_code == 403
            assert requested == [
                url,
                "https://video.example/video.m3u8",
                "https://video.example/segment.ts",
            ]
        finally:
            await service.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("available", [True, False])
def test_ak47live_starts_direct_hls_without_browser_discovery(monkeypatch, available):
    url = "https://video.example/main.m3u8"

    async def read(client, resource, headers):
        assert headers == {}
        if resource == url:
            return b"#EXTM3U\n#EXTINF:4,\nsegment.ts\n", resource, 200, {}
        assert resource == "https://video.example/segment.ts"
        if not available:
            raise httpx.HTTPStatusError(
                "Denied", request=httpx.Request("GET", resource), response=httpx.Response(403)
            )
        return b"\x47video", resource, 200, {"content-type": "video/MP2T"}

    async def unexpected(*args):
        pytest.fail("Direct HLS must not use browser discovery")

    async def scenario():
        service = MediaService()
        monkeypatch.setattr("app.media.read_public", read)
        monkeypatch.setattr(service, "discover", unexpected)
        monkeypatch.setattr("app.media.read_browser_public", unexpected)
        try:
            source = {"url": url, "label": "Ak47Live · CH 2", "direct_hls": True}
            if available:
                result = await service.start(source)
                assert result["label"] == source["label"]
                assert result["url"].startswith("/api/media/")
                assert not service.playbacks[result["session"]].browser_http
            else:
                with pytest.raises(HTTPException) as exc:
                    await service.start(source)
                assert exc.value.status_code == 422
                assert "HTTP 403" in exc.value.detail
                assert not service.playbacks
        finally:
            await service.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("working_player", ["player", "hub"])
def test_daddylive_reaches_advertised_players_within_the_deadline(monkeypatch, working_player):
    async def scenario():
        service = MediaService()
        clicks = []
        waits = []
        loop = asyncio.get_running_loop()
        found = loop.create_future()
        elapsed = 0.0
        working_url = f"https://dlstreams.pk/{working_player}/stream-10.php"

        class Button:
            def __init__(self, target):
                self.target = target

            async def get_attribute(self, name):
                assert name == "data-url"
                return self.target

            async def is_visible(self):
                return True

            async def click(self, **kwargs):
                clicks.append(self.target)
                if self.target == working_url:
                    found.set_result(("https://video.example/live.m3u8", {}))

        class Buttons:
            first = None

            def __init__(self):
                self.first = self

            async def wait_for(self, **kwargs):
                pass

            async def all(self):
                return [
                    Button("https://dlstreams.pk/stream/stream-10.php"),
                    Button("https://other.example/hub/stream-10.php"),
                    Button("https://dlstreams.pk/hub/stream-11.php"),
                    Button("https://dlstreams.pk/plus/stream-10.php"),
                    Button("https://dlstreams.pk/player/stream-11.php"),
                    Button("https://dlstreams.pk/player/stream-10.php"),
                    Button("https://dlstreams.pk/cast/stream-10.php"),
                    Button("https://dlstreams.pk/watch/stream-10.php"),
                    Button("https://dlstreams.pk/casting/stream-10.php"),
                    Button("https://dlstreams.pk/hub/stream-10.php"),
                ]

        class Page:
            url = "https://dlstreams.pk/watch.php?id=10"

            def locator(self, selector):
                assert selector == "button[data-url]"
                return Buttons()

        async def quick_wait(awaitable, timeout):
            nonlocal elapsed
            waits.append(timeout)
            if found.done():
                return await awaitable
            awaitable.cancel()
            elapsed += timeout
            raise TimeoutError

        monkeypatch.setattr(loop, "time", lambda: elapsed)
        monkeypatch.setattr(asyncio, "wait_for", quick_wait)
        try:
            await service.try_daddylive_players(Page(), found)
            assert clicks[0] == "https://dlstreams.pk/player/stream-10.php"
            assert clicks[-1] == working_url
            assert len(clicks) == (1 if working_player == "player" else 6)
            assert elapsed < 12
            assert waits[:2] == pytest.approx([2.2, 6])
            assert found.result() == ("https://video.example/live.m3u8", {})
        finally:
            await service.close()

    asyncio.run(scenario())
