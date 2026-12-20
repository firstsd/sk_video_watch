"""Load schedules and source references from the supported providers."""

import asyncio
import hashlib
import ipaddress
import json
import math
import re
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

PROVIDERS = {
    "ppv": "https://ppv.st/",
    "streamfree": "https://streamfree.top/",
    "fsl": "https://freestreams-live1g.pk/football-streamz5/",
    "daddylive": "https://dlstreams.pk/",
}
NAMES = {"ppv": "PPV.st", "streamfree": "StreamFree", "fsl": "FSL", "daddylive": "DaddyLive"}
PPV_FEED = "https://api.ppv.st/api/streams"
GOLAZO_PAGE = "https://www.cbssports.com/watch/cbs-sports-golazo-network"
GOLAZO_NAME = "CBS Sports Golazo Network"


def public_https(value):
    """Validate browser destinations; never accept script URLs or local hosts."""
    if not isinstance(value, str) or any(c.isspace() for c in value) or "\\" in value:
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        if parts.scheme != "https" or not host or parts.username or parts.password:
            return None
        if parts.port not in (None, 443):
            return None
        if "." not in host or host.endswith((".localhost", ".local", ".internal")):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            pass
        return value
    except ValueError:
        return None


def timestamp(value, divisor=1):
    try:
        result = float(value) / divisor
        return result if math.isfinite(result) and 0 < result < 253402300800 else None
    except (ValueError, TypeError):
        return None


def event(provider, identifier, title, starts_at, league="", sport="football", **extra):
    return {
        "id": hashlib.sha256(f"{provider}:{sport}:{identifier}".encode()).hexdigest()[:24],
        "provider": provider,
        "sport": sport,
        "title": str(title),
        "starts_at": starts_at,
        "league": str(league or "Football"),
        "page_url": PROVIDERS[provider],
        **extra,
    }


def parse_ppv(data):
    if not isinstance(data, dict) or data.get("success") is not True:
        raise ValueError("PPV.st listing request failed")
    groups = data.get("streams")
    if not isinstance(groups, list):
        raise TypeError("Unexpected PPV.st listing format")

    matches = {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        category = group.get("category")
        if category not in ("Football", "Basketball"):
            continue
        rows = group.get("streams")
        if not isinstance(rows, list):
            raise TypeError("Unexpected PPV.st category format")
        sport = "football" if category == "Football" else "basketball"
        for row in rows:
            if not isinstance(row, dict) or row.get("always_live"):
                continue
            slug, title, league = row.get("uri_name"), row.get("name"), row.get("tag")
            if sport == "basketball" and league != "NBA":
                continue
            if not isinstance(title, str) or not title.strip():
                continue
            # Accept only path segments from the feed and build the URL on ppv.st.
            if not isinstance(slug, str) or not re.fullmatch(r"[\w-]+(?:/[\w-]+)*", slug, re.ASCII):
                continue
            starts_at = timestamp(row.get("starts_at"))
            matches[slug] = event(
                "ppv",
                slug,
                title,
                starts_at,
                league,
                sport=sport,
                external_watch=True,
                page_url=f"{PROVIDERS['ppv']}live/{slug}",
            )
    return list(matches.values())


def parse_streamfree(data):
    if not isinstance(data, dict) or not isinstance(data.get("streams"), list):
        raise TypeError("Unexpected stream listing response")
    result = []
    for row in data["streams"]:
        if not isinstance(row, dict) or not row.get("stream_key") or not row.get("name"):
            continue
        category = row.get("category")
        sport = {"soccer": "football", "basketball": "basketball"}.get(category)
        if sport is None:
            continue
        key = str(row["stream_key"])
        result.append(
            event(
                "streamfree",
                key,
                row["name"],
                timestamp(row.get("match_timestamp")),
                row.get("league") or ("NBA" if sport == "basketball" else "Football"),
                sport=sport,
                key=key,
                page_url=f"https://streamfree.top/player/{category}/{quote(key, safe='')}",
            )
        )
    return result


def parse_golazo(html):
    """Read only the live channel CBS publishes in the watch page's VideoObject."""
    for script in BeautifulSoup(html, "html.parser").select('script[type="application/ld+json"]'):
        try:
            video = json.loads(script.string or "")
        except json.JSONDecodeError:
            continue
        if not isinstance(video, dict) or video.get("@type") != "VideoObject":
            continue
        company = video.get("productionCompany")
        if not isinstance(company, dict) or company.get("name") != GOLAZO_NAME:
            continue
        url = public_https(video.get("contentUrl"))
        if url:
            parts = urlsplit(url)
            if parts.hostname == "dai.google.com" and re.fullmatch(
                r"/linear/hls/event/[a-zA-Z0-9_-]+/master[.]m3u8", parts.path
            ):
                return url
    raise ValueError("CBS did not publish the Golazo live playlist")


def parse_daddylive(html, now=None):
    """Parse public football and NBA schedule cards, retaining their channel links."""
    soup = BeautifulSoup(html, "html.parser")
    days = soup.select(".schedule__day")
    if not days:
        raise ValueError("DaddyLive schedule missing")
    zone = ZoneInfo("Europe/London")
    today = (now or datetime.now(zone)).astimezone(zone).date()
    matches = {}
    for day in days:
        heading = day.select_one(".schedule__dayTitle")
        date_text = re.search(
            r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\s+(\d{4})",
            heading.get_text(" ", strip=True) if heading else "",
        )
        if not date_text:
            continue
        try:
            date = (
                datetime.strptime(" ".join(date_text.groups()), "%d %b %Y")
                .replace(tzinfo=zone)
                .date()
            )
        except ValueError:
            continue
        if not today - timedelta(days=1) <= date <= today + timedelta(days=7):
            continue
        for category in day.select(".schedule__category"):
            heading = category.select_one(".card__meta")
            label = heading.get_text(" ", strip=True) if heading else ""
            if "⚽" in label or "soccer" in label.lower():
                sport = "football"
            elif label.startswith("NBA Basketball"):
                sport = "basketball"
            else:
                continue
            previous = None
            day_offset = 0
            for row in category.select(".schedule__event"):
                title_node = row.select_one(".schedule__eventTitle")
                time_node = row.select_one(".schedule__time")
                if not title_node or not time_node:
                    continue
                try:
                    kickoff = (
                        datetime.strptime(time_node.get_text(strip=True), "%H:%M")
                        .replace(tzinfo=zone)
                        .time()
                    )
                except ValueError:
                    continue
                # The schedule groups late-night events with the previous evening.
                if previous and previous.hour >= 18 and kickoff.hour < 6:
                    day_offset = 1
                previous = kickoff
                start = datetime.combine(date + timedelta(days=day_offset), kickoff, tzinfo=zone)
                title = re.sub(
                    r"[⚽🏀🏴\U0001F1E6-\U0001F1FF\U000E0020-\U000E007F\uFE0F]",
                    "",
                    title_node.get_text(" ", strip=True),
                )
                title = " ".join(title.split())
                league, sep, name = title.partition(" : ")
                if not sep:
                    name, league = title, "NBA" if sport == "basketball" else "Football"
                channels = []
                for link in row.select(".schedule__channels a[href]"):
                    url = public_https(urljoin(PROVIDERS["daddylive"], link["href"]))
                    if not url:
                        continue
                    parts = urlsplit(url)
                    if parts.hostname != "dlstreams.pk" or parts.path != "/watch.php":
                        continue
                    channel = re.fullmatch(r"id=([0-9]+)", parts.query)
                    if not channel or not int(channel[1]):
                        continue
                    channels.append(
                        {"url": url, "label": "DaddyLive · " + link.get_text(" ", strip=True)}
                    )
                if not channels or not name:
                    continue
                key = (sport, start.timestamp(), name.casefold())
                if key in matches:
                    known = {channel["url"] for channel in matches[key]["channels"]}
                    matches[key]["channels"].extend(c for c in channels if c["url"] not in known)
                    continue
                matches[key] = event(
                    "daddylive",
                    str(key),
                    name,
                    start.timestamp(),
                    league,
                    sport=sport,
                    channels=channels,
                    page_url=channels[0]["url"],
                )
    return list(matches.values())


def parse_fsl(html):
    soup = BeautifulSoup(html, "html5lib")
    table = soup.select_one("#myTable")
    if table is None:
        raise ValueError(
            "Football table missing; the site may have changed or blocked this request"
        )
    result = []
    for row in table.select("tr"):
        title = row.select_one(".event-title")
        if not title:
            continue
        channels = []
        for link in row.select(".buttoncontainer a[href]"):
            url = public_https(urljoin(PROVIDERS["fsl"], link["href"]))
            if url and urlsplit(url).hostname == "freestreams-live1g.pk":
                channels.append({"label": link.get_text(" ", strip=True), "url": url})
        name = title.get_text(" ", strip=True)
        league = row.select_one(".leaguename")
        result.append(
            event(
                "fsl",
                row.get("id") or name,
                name,
                timestamp(row.get("data-timestamp"), 1000),
                league.get_text(" ", strip=True) if league else "Football",
                channels=channels,
            )
        )
    return result


def parse_frames(html, page_url, label):
    soup = BeautifulSoup(html, "html.parser")
    # Restrict extraction to the article, excluding sidebar/chat frames.
    article = soup.select_one(".entry-content") or soup.select_one("article")
    if article is None:
        return []
    result = []
    for frame in article.select("iframe[src], iframe[data-src]"):
        url = public_https(urljoin(page_url, frame.get("src") or frame.get("data-src", "")))
        if url and "chatango.com" not in urlsplit(url).hostname:
            result.append({"label": label, "url": url})
    return result


async def fetch(client, url, as_json=True):
    # No automatic redirects: changed provider domains must be reviewed explicitly.
    async with client.stream("GET", url) as response:
        response.raise_for_status()
        chunks = bytearray()
        async for chunk in response.aiter_bytes():
            chunks.extend(chunk)
            if len(chunks) > 4_000_000:
                raise ValueError("Provider response too large")
        return json.loads(chunks) if as_json else chunks.decode("utf-8", errors="replace")


def failure(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        return f"Provider returned HTTP {exc.response.status_code}"
    if isinstance(exc, httpx.TimeoutException):
        return "Provider timed out"
    if isinstance(exc, httpx.RequestError):
        return "Could not connect to provider"
    return "Provider format changed or response could not be read"


async def load_provider(client, provider):
    if provider == "ppv":
        return parse_ppv(await fetch(client, PPV_FEED))
    if provider == "streamfree":
        return parse_streamfree(await fetch(client, "https://streamfree.top/api/v1/streams"))
    if provider == "daddylive":
        return parse_daddylive(await fetch(client, PROVIDERS[provider], as_json=False))
    return parse_fsl(await fetch(client, PROVIDERS["fsl"], as_json=False))


def streamfree_page_sources(html, match):
    """Read JSON literals only. Never run player-page scripts or guess embed URLs."""
    values = {}
    for name, raw in re.findall(
        r"^\s*const\s+(STREAM_KEY|CATEGORY|INITIAL_SOURCES|IFRAME_URL|BACKUP_SOURCES)"
        r"\s*=\s*([^\r\n]+?);\s*$",
        html,
        re.MULTILINE,
    ):
        try:
            values[name] = json.loads(raw)
        except (ValueError, RecursionError):
            continue
    category = "soccer" if match["sport"] == "football" else "basketball"
    if values.get("STREAM_KEY") != match["key"] or values.get("CATEGORY") != category:
        return [], []
    direct = values.get("INITIAL_SOURCES")
    direct = direct if isinstance(direct, list) else []
    if public_https(values.get("IFRAME_URL")):
        direct = [values["IFRAME_URL"]]
    backups = values.get("BACKUP_SOURCES")
    # StreamFree only displays backups starting two minutes before kickoff.
    if not isinstance(backups, list) or (match["starts_at"] or 0) > time.time() + 120:
        backups = []
    return direct, backups


def streamfree_sources(entries, match, *, backup=False):
    streams = []
    for i, entry in enumerate(entries, 1):
        # Older feeds used URL strings without quality or live flags.
        source = entry if isinstance(entry, dict) else {"url": entry}
        url = public_https(source.get("url"))
        if not url or source.get("live") is False:
            continue
        label = f"StreamFree · Source {i}"
        if backup:
            name = source.get("name")
            label = f"StreamFree · Backup {i}"
            if isinstance(name, str) and name.strip():
                label += f" · {name.strip()}"
        quality = source.get("quality")
        if isinstance(quality, str) and quality.strip():
            label += f" · {quality.strip()}"
        stream = {"url": url, "label": label}
        parts = urlsplit(url)
        if backup:
            # The provider loads each third-party player unchanged.
            stream.update(backup=True, discovery_referer=match["page_url"])
        elif parts.hostname in ("strmfree.st", "streamfree.top") and parts.path.startswith(
            "/embed/"
        ):
            page = urlsplit(match["page_url"])
            query = [
                item
                for item in parse_qsl(parts.query, keep_blank_values=True)
                if item[0] != "autostart"
            ]
            query.append(("autostart", "1"))
            stream["discovery_url"] = urlunsplit(
                (page.scheme, page.netloc, parts.path, urlencode(query), "")
            )
            stream["discovery_referer"] = match["page_url"]
        streams.append(stream)
    return streams


async def resolve_streamfree(client, match):
    key = quote(match["key"], safe="")
    warnings = []
    try:
        data = await fetch(client, f"https://streamfree.top/api/v1/sources/{key}")
        if isinstance(data, dict) and isinstance(data.get("sources"), list):
            streams = streamfree_sources(data["sources"], match)
            if streams:
                return streams, warnings
            if not data["sources"]:
                warnings.append("StreamFree API returned 0 direct sources.")
            elif all(isinstance(s, dict) and s.get("live") is False for s in data["sources"]):
                warnings.append("StreamFree API lists direct sources, but none are live.")
            else:
                warnings.append("StreamFree API returned no usable direct sources.")
        else:
            warnings.append("StreamFree API returned an unexpected response.")
    except (httpx.HTTPError, ValueError) as exc:
        warnings.append(f"StreamFree API lookup failed. {failure(exc)}.")

    # The lightweight API omits the backup players listed on the match page.
    try:
        html = await fetch(client, match["page_url"], as_json=False)
        direct, backups = streamfree_page_sources(html, match)
    except (httpx.HTTPError, ValueError) as exc:
        warnings.append(f"StreamFree match page: {failure(exc)}")
        return [], warnings
    streams = streamfree_sources(direct, match)
    streams.extend(streamfree_sources(backups, match, backup=True))
    return streams, warnings


async def resolve(client, match):
    """Resolve only source references obtained from the known providers."""
    provider = match["provider"]
    if match.get("external_watch"):
        return {
            "streams": [],
            "warnings": [f"Open the match on {NAMES[provider]} to watch."],
            "page_url": match["page_url"],
        }
    streams = []
    warnings = []
    if provider == "streamfree":
        streams, warnings = await resolve_streamfree(client, match)
    elif provider == "daddylive":
        streams = [
            dict(channel, discovery_referer=PROVIDERS["daddylive"])
            for channel in match.get("channels", [])[:64]
        ]
    elif provider == "fsl":
        channels = match.get("channels", [])[:16]
        results = await asyncio.gather(
            *(fetch(client, channel["url"], as_json=False) for channel in channels),
            return_exceptions=True,
        )
        for label, data in zip(channels, results):
            if isinstance(data, Exception):
                warnings.append(f"{label['label']}: {failure(data)}")
                continue
            for stream in parse_frames(data, label["url"], label["label"]):
                stream["discovery_url"] = label["url"]
                streams.append(stream)
    # The same iframe can be returned by several channels.
    unique = {}
    for stream in streams:
        unique.setdefault(stream["url"], stream)
    for stream in unique.values():
        stream["id"] = hashlib.sha256(stream["url"].encode()).hexdigest()[:24]
    return {"streams": list(unique.values()), "warnings": warnings, "page_url": match["page_url"]}
