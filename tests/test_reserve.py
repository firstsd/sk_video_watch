import asyncio
from contextlib import asynccontextmanager

from app.media import MediaService, Playback
from app.reserve import SegmentReserve, live_segments


def playlist(start=10, count=4):
    lines = [
        "#EXTM3U",
        "#EXT-X-TARGETDURATION:6",
        f"#EXT-X-MEDIA-SEQUENCE:{start}",
    ]
    for index in range(start, start + count):
        lines.extend(["#EXTINF:6,", f"segment{index}.ts"])
    return "\n".join(lines) + "\n"


def test_prefetch_serves_complete_segments_and_retains_consecutive_history(monkeypatch):
    async def scenario():
        service = MediaService()
        playback = Playback("test", {})
        service.playbacks[playback.id] = playback
        head = "https://video.example/live.m3u8"
        key = playback.grant(head).rsplit("/", 1)[-1]
        current = playlist()
        requests = []
        executing = 0
        concurrent = 0

        @asynccontextmanager
        async def open_media(client, url, headers, byte_range=None):
            async def chunks():
                yield current.encode() if url == head else b"video bytes"

            requests.append(url)
            yield chunks(), url, 200, {"content-type": "application/octet-stream"}

        async def prefetch(client, url, headers):
            nonlocal executing, concurrent
            executing += 1
            concurrent = max(concurrent, executing)
            requests.append(url)
            await asyncio.sleep(0.01)
            executing -= 1
            return b"video bytes", url, 200, {}

        monkeypatch.setattr("app.media.open_public", open_media)
        monkeypatch.setattr("app.media.read_public", prefetch)
        try:
            response = await service.resource("test", key)
            initial = response.body.decode()
            paths = live_segments(initial)
            assert len(paths) == 4
            while service.reserve.active:
                await asyncio.gather(*list(service.reserve.active.values()))
            assert concurrent == 3
            assert service.reserve.status("test")["segments"] == 4
            before = len(requests)
            cached = await service.resource("test", paths[0].rsplit("/", 1)[-1])
            assert cached.body == b"video bytes"
            assert len(requests) == before
            current = playlist(start=12)
            newer = await service.resource("test", key)
            assert "#EXT-X-MEDIA-SEQUENCE:10" in newer.body.decode()
            assert len(live_segments(newer.body.decode())) == 6
            service.stop("test")
            assert service.reserve.status("test")["segments"] == 0
            assert not service.reserve.pending
        finally:
            await service.close()

    asyncio.run(scenario())


def test_unsupported_playlists_and_disabled_reserve_preserve_original_delivery():
    text = playlist().replace("#EXTINF:6,", '#EXT-X-KEY:METHOD=AES-128,URI="key"\n#EXTINF:6,', 1)
    assert not live_segments(text)
    assert not live_segments(playlist().replace("#EXTINF:6,", "#EXT-X-BYTERANGE:10@0\n#EXTINF:6,"))
    cache = SegmentReserve(depth=0)
    assert cache.extend("s", "p", text) == text


def test_disk_cache_limit_and_sequence_identity():
    async def scenario():
        reserve = SegmentReserve(depth=3, max_bytes=8)

        async def download(key):
            return b"12345"

        try:
            p = Playback("session", {})
            text = p.playlist(playlist(count=3), "https://video.example/p.m3u8")
            reserve.schedule("session", text, download)
            while reserve.active:
                await asyncio.gather(*list(reserve.active.values()))
            assert reserve.size <= 8
            assert reserve.status("session")["segments"] == 1
            first = p.playlist(playlist(start=10, count=1), "https://video.example/p.m3u8")
            second = p.playlist(
                playlist(start=11, count=1).replace("segment11", "segment10"),
                "https://video.example/p.m3u8",
            )
            assert live_segments(first) != live_segments(second)
        finally:
            await reserve.close()
        assert reserve.directory is None

    asyncio.run(scenario())
