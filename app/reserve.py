"""Bounded disk prefetch for the live HLS playlists a viewer actually requests."""

import asyncio
import hashlib
import logging
import tempfile
import time
from collections import OrderedDict
from pathlib import Path

import httpx
from curl_cffi.requests import RequestsError

logger = logging.getLogger(__name__)


def live_segments(playlist):
    """Return complete segment paths, never keys, variants, maps or byte ranges."""
    if (
        "#EXTINF:" not in playlist
        or "#EXT-X-MEDIA-SEQUENCE:" not in playlist
        or any(
            tag in playlist
            for tag in ("#EXT-X-ENDLIST", "#EXT-X-BYTERANGE", "#EXT-X-KEY:", "#EXT-X-PART:")
        )
    ):
        return []
    paths = []
    segment = False
    for line in playlist.splitlines():
        if line.startswith("#EXTINF:"):
            segment = True
        elif line and not line.startswith("#"):
            if segment:
                paths.append(line)
            segment = False
    return paths


def simple_window(playlist):
    """Parse a complete, unencrypted live window whose sequence can be extended safely."""
    header, segments, block = [], [], []
    sequence = None
    for line in playlist.splitlines():
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                sequence = int(line.split(":", 1)[1])
            except ValueError:
                return None
            header.append(line)
        elif line.startswith(("#EXTINF:", "#EXT-X-PROGRAM-DATE-TIME:")):
            block.append(line)
        elif not line or line.startswith("##"):
            continue
        elif line.startswith(
            (
                "#EXTM3U",
                "#EXT-X-VERSION:",
                "#EXT-X-TARGETDURATION:",
                "#EXT-X-DISCONTINUITY-SEQUENCE:",
            )
        ) or (line == "#EXT-X-INDEPENDENT-SEGMENTS"):
            if block or segments:
                return None
            header.append(line)
        elif not line.startswith("#") and any(tag.startswith("#EXTINF:") for tag in block):
            segments.append([*block, line])
            block.clear()
        else:
            # Preserve complex HLS playlists exactly as supplied, including encryption,
            # discontinuities, byte ranges, alternate maps and low-latency parts.
            return None
    if sequence is None or sequence < 0 or not segments or block:
        return None
    return header, sequence, segments


class SegmentReserve:
    """Three parallel downloads across all viewers and one size-limited temporary cache."""

    def __init__(self, depth=32, max_bytes=256 * 1024 * 1024):
        self.depth = depth
        self.max_bytes = max_bytes
        self.directory = None
        self.cached = OrderedDict()
        self.pending = OrderedDict()
        self.active = {}
        self.requested = {}
        self.history = {}
        self.size = 0
        self.closed = False

    def _path(self, identity):
        if self.directory is None:
            self.directory = tempfile.TemporaryDirectory(prefix="matchday-segments-")
        name = hashlib.sha256(":".join(identity).encode()).hexdigest()
        return Path(self.directory.name) / name

    def _discard(self, identity):
        path, size = self.cached.pop(identity)
        self.size -= size
        path.unlink(missing_ok=True)

    def schedule(self, session, playlist, download):
        if not self.depth or self.closed:
            return
        # Only paths produced by Playback.playlist() can be scheduled.
        prefix = f"/api/media/{session}/"
        now = time.monotonic()
        self.requested = {key: at for key, at in self.requested.items() if now - at < 180}
        for path in live_segments(playlist)[-self.depth :]:
            if not path.startswith(prefix):
                continue
            key = path[len(prefix) :]
            identity = (session, key)
            if identity in self.cached or identity in self.active or identity in self.requested:
                continue
            self.pending.setdefault(identity, download)
        # Limit speculative work even with several variants or tabs.
        while len(self.pending) > self.depth * 3:
            self.pending.popitem(last=False)
        self._pump()

    def extend(self, session, track, playlist):
        """Prepend only consecutive, already downloaded segments from earlier windows."""
        if not self.depth:
            return playlist
        window = simple_window(playlist)
        if window is None:
            self.history.pop((session, track), None)
            return playlist
        header, sequence, segments = window
        signature = tuple(line for line in header if not line.startswith("#EXT-X-MEDIA-SEQUENCE:"))
        previous, history = self.history.get((session, track), (None, {}))
        if previous != signature:
            history = {}
        if history and (
            sequence < min(history)
            or any(
                number in history and history[number][-1] != block[-1]
                for number, block in enumerate(segments, sequence)
            )
        ):
            history.clear()
        history.update(enumerate(segments, sequence))
        oldest = sequence
        prefix = []
        while len(segments) + len(prefix) < self.depth:
            prior = history.get(oldest - 1)
            if not prior or (session, prior[-1].rsplit("/", 1)[-1]) not in self.cached:
                break
            oldest -= 1
            prefix.append(prior)
        floor = sequence + len(segments) - max(self.depth * 2, len(segments))
        self.history[(session, track)] = (
            signature,
            {number: block for number, block in history.items() if number >= floor},
        )
        if not prefix:
            return playlist
        header = [
            f"#EXT-X-MEDIA-SEQUENCE:{oldest}" if line.startswith("#EXT-X-MEDIA-SEQUENCE:") else line
            for line in header
        ]
        return (
            "\n".join(header + [line for block in [*reversed(prefix), *segments] for line in block])
            + "\n"
        )

    def _pump(self):
        while not self.closed and len(self.active) < 3 and self.pending:
            identity, download = self.pending.popitem(last=False)
            self.active[identity] = asyncio.create_task(self._fetch(identity, download))

    async def _fetch(self, identity, download):
        try:
            async with asyncio.timeout(14):
                data = await download(identity[1])
            self.save(identity, data)
        except (OSError, ValueError, TimeoutError, httpx.HTTPError, RequestsError) as exc:
            logger.debug("Segment prefetch failed (%s)", type(exc).__name__)
        finally:
            self.active.pop(identity, None)
            self._pump()

    def save(self, identity, data):
        if self.closed or identity in self.cached or not data or len(data) > self.max_bytes:
            return
        # The filename is published to the cache index only after its full write.
        try:
            path = self._path(identity)
            try:
                path.write_bytes(data)
            except OSError:
                path.unlink(missing_ok=True)
                raise
        except OSError:
            return
        self.cached[identity] = (path, len(data))
        self.size += len(data)
        while self.size > self.max_bytes or len(self.cached) > max(32, self.depth * 3):
            self._discard(next(iter(self.cached)))

    def wanted(self, session, key):
        return (session, key) in self.requested

    async def get(self, session, key):
        identity = (session, key)
        # Viewer requests take priority over queued speculative work.
        if identity in self.pending:
            self.pending.pop(identity)
            self.requested[identity] = time.monotonic()
        task = self.active.get(identity)
        if task:
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling() or not task.cancelled():
                    raise
            if identity not in self.cached and not task.cancelled():
                self.requested[identity] = time.monotonic()
        if identity in self.cached:
            path, _ = self.cached[identity]
            self.cached.move_to_end(identity)
            try:
                return path.read_bytes()
            except OSError:
                self._discard(identity)
        return None

    def status(self, session):
        return {
            "segments": sum(key[0] == session for key in self.cached),
            "bytes": sum(size for key, (_, size) in self.cached.items() if key[0] == session),
            "enabled": bool(self.depth),
        }

    def stop(self, session):
        for identity in list(self.pending):
            if identity[0] == session:
                self.pending.pop(identity)
        for identity, task in list(self.active.items()):
            if identity[0] == session:
                task.cancel()
        for identity in list(self.cached):
            if identity[0] == session:
                self._discard(identity)
        self.requested = {key: at for key, at in self.requested.items() if key[0] != session}
        self.history = {key: value for key, value in self.history.items() if key[0] != session}

    async def close(self):
        self.closed = True
        self.pending.clear()
        tasks = list(self.active.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.cached.clear()
        self.history.clear()
        self.size = 0
        if self.directory:
            self.directory.cleanup()
            self.directory = None
