"""Load schedules and source references from the supported providers."""

import asyncio
import hashlib
import ipaddress
import math
import re
from datetime import UTC, datetime
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup

PRIMARY_PROVIDERS = {
    "ppv": "https://ppv.st/",
    "streamfree": "https://streamfree.top/",
    "fsl": "https://freestreams-live1g.pk/football-streamz5/",
}
PROVIDERS = {**PRIMARY_PROVIDERS, "bintv": "https://www.bintv.cc/"}
NAMES = {"ppv": "PPV.st", "streamfree": "StreamFree", "fsl": "FSL", "bintv": "BinTV"}
PPV_FEED = "https://api.ppv.st/api/streams"
BINTV_FEED = "https://api.bintv.link/api/public/bintvjson"

# BinTV groups NBA, college, and international games under the same category.
NBA_TEAMS = {
    "atlanta hawks",
    "boston celtics",
    "brooklyn nets",
    "charlotte hornets",
    "chicago bulls",
    "cleveland cavaliers",
    "dallas mavericks",
    "denver nuggets",
    "detroit pistons",
    "golden state warriors",
    "houston rockets",
    "indiana pacers",
    "los angeles clippers",
    "la clippers",
    "los angeles lakers",
    "la lakers",
    "memphis grizzlies",
    "miami heat",
    "milwaukee bucks",
    "minnesota timberwolves",
    "new orleans pelicans",
    "new york knicks",
    "oklahoma city thunder",
    "orlando magic",
    "philadelphia 76ers",
    "phoenix suns",
    "portland trail blazers",
    "sacramento kings",
    "san antonio spurs",
    "toronto raptors",
    "utah jazz",
    "washington wizards",
}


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


def parse_bintv(data):
    groups = ("Live Events", "Upcoming Events")
    if not isinstance(data, dict) or not any(group in data for group in groups):
        raise ValueError("Missing BinTV event listings")
    matches = {}
    for group in groups:
        rows = data.get(group, [])
        if not isinstance(rows, list):
            raise TypeError("Invalid BinTV event listings")
        for row in rows:
            if not isinstance(row, dict):
                continue
            key, title = row.get("ID"), row.get("Name")
            if (
                not isinstance(key, str)
                or not key
                or key in matches
                or not isinstance(title, str)
                or not title.strip()
            ):
                continue
            if row.get("Category") == "Soccer":
                sport, league = "football", "Football"
            elif row.get("Category") == "NBA":
                sport, league = "basketball", "NBA"
            elif row.get("Category") == "Basketball":
                teams = re.split(r"\s+(?:vs\.?|@|at)\s+", title.strip().casefold())
                if len(teams) != 2 or not all(team in NBA_TEAMS for team in teams):
                    continue
                sport, league = "basketball", "NBA"
            else:
                continue
            try:
                start = (
                    datetime.strptime(row["Date"], "%Y-%m-%d %H:%M UTC")
                    .replace(tzinfo=UTC)
                    .timestamp()
                )
            except (KeyError, TypeError, ValueError):
                start = None
            sources = {}
            entries = row.get("Streams")
            for i, item in enumerate(entries if isinstance(entries, list) else [], 1):
                url = public_https(item.get("Iframe")) if isinstance(item, dict) else None
                if url and urlsplit(url).hostname == "bintv-sources.pages.dev":
                    label = item.get("Name") or f"Source {i}"
                    sources.setdefault(url, {"url": url, "label": f"BinTV · {label}"})
            matches[key] = event(
                "bintv",
                key,
                title,
                start,
                league,
                sport=sport,
                sources=list(sources.values()),
                page_url="https://bintv-cc.pages.dev/?" + urlencode({"src": key, "t": title}),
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
        import json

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
    if provider == "bintv":
        return parse_bintv(await fetch(client, BINTV_FEED))
    if provider == "ppv":
        return parse_ppv(await fetch(client, PPV_FEED))
    if provider == "streamfree":
        return parse_streamfree(await fetch(client, "https://streamfree.top/api/v1/streams"))
    return parse_fsl(await fetch(client, PROVIDERS["fsl"], as_json=False))


async def resolve(client, match):
    """Resolve only source references obtained from the known providers."""
    provider = match["provider"]
    if match.get("external_watch"):
        return {
            "streams": [],
            "warnings": [f"Open the match on {NAMES[provider]} to watch."],
            "page_url": match["page_url"],
        }
    tasks = []
    labels = []
    if provider == "streamfree":
        key = quote(match["key"], safe="")
        tasks.append(fetch(client, f"https://streamfree.top/api/v1/sources/{key}"))
        labels.append("StreamFree")
    elif provider == "fsl":
        for channel in match.get("channels", [])[:16]:
            tasks.append(fetch(client, channel["url"], as_json=False))
            labels.append(channel)
    results = await asyncio.gather(*tasks, return_exceptions=True)
    streams = [dict(s) for s in match["sources"]] if provider == "bintv" else []
    warnings = []
    for label, data in zip(labels, results):
        if isinstance(data, Exception):
            warnings.append(
                f"{label['label'] if isinstance(label, dict) else label}: {failure(data)}"
            )
            continue
        if (
            provider == "streamfree"
            and isinstance(data, dict)
            and isinstance(data.get("sources"), list)
        ):
            for i, source in enumerate(data["sources"], 1):
                # StreamFree now includes quality metadata; older responses used URL strings.
                url = public_https(source.get("url") if isinstance(source, dict) else source)
                if url:
                    label = f"StreamFree · Source {i}"
                    quality = source.get("quality") if isinstance(source, dict) else None
                    if isinstance(quality, str) and quality.strip():
                        label += f" · {quality.strip()}"
                    stream = {"url": url, "label": label}
                    parts = urlsplit(url)
                    page = urlsplit(match["page_url"])
                    # StreamFree's own page uses same-mirror embeds with autoplay.
                    # The API can still advertise embeds on a different mirror.
                    if parts.hostname in (
                        "strmfree.st",
                        "streamfree.top",
                    ) and parts.path.startswith("/embed/"):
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
        elif provider == "fsl" and isinstance(data, str):
            for stream in parse_frames(data, label["url"], label["label"]):
                stream["discovery_url"] = label["url"]
                streams.append(stream)
        else:
            warnings.append(f"{label}: Unexpected source response")
    # The same iframe can be returned by several channels.
    unique = {stream["url"]: stream for stream in streams}
    for stream in unique.values():
        stream["id"] = hashlib.sha256(stream["url"].encode()).hexdigest()[:24]
    return {"streams": list(unique.values()), "warnings": warnings, "page_url": match["page_url"]}
