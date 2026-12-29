"""Load schedules and source references from the supported providers."""

import asyncio
import hashlib
import ipaddress
import json
import math
import re
import time
import unicodedata
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

# StreamFree's embed currently recognizes the .st watch page for autoplay.
STREAMFREE_ORIGIN = "https://strmfree.st"
STREAMFREE_FALLBACK_ORIGIN = "https://strmfree.pk"
STREAMFREE_HOSTS = ("strmfree.pk", "strmfree.st", "streamfree.top")

PROVIDERS = {
    "ak47live": "https://fawasp.pages.dev/playlist.txt",
    "streamfree": f"{STREAMFREE_ORIGIN}/",
    "ppv": "https://ppv.st/",
    "daddylive": "https://dlstreams.pk/",
}
NAMES = {
    "ak47live": "Ak47Live",
    "streamfree": "StreamFree",
    "ppv": "PPV.st",
    "daddylive": "DaddyLive",
}
AK47_FEEDS = (PROVIDERS["ak47live"], "https://axsp.pages.dev/playlist.txt")
PPV_FEED = "https://api.ppv.st/api/streams"
GOLAZO_PAGE = "https://www.cbssports.com/watch/cbs-sports-golazo-network"
GOLAZO_NAME = "CBS Sports Golazo Network"

MAJOR_FOOTBALL_COMPETITIONS = (
    (
        ("england", "english"),
        (
            "premier league",
            "epl",
            "fa cup",
            "efl cup",
            "efl cup carabao cup",
            "league cup",
            "football league cup",
            "carabao cup",
            "carling cup",
            "capital one cup",
            "community shield",
            "fa community shield",
            "efl trophy",
            "football league trophy",
            "vertu trophy",
        ),
    ),
    (
        ("spain", "spanish"),
        (
            "la liga",
            "laliga",
            "la liga ea sports",
            "laliga ea sports",
            "copa del rey",
            "supercopa de espana",
        ),
    ),
    (
        ("italy", "italian"),
        ("serie a", "serie a enilive", "coppa italia", "supercoppa italiana"),
    ),
    (
        ("germany", "german"),
        ("bundesliga", "1 bundesliga", "dfb pokal", "dfl supercup", "franz beckenbauer supercup"),
    ),
    (
        ("france", "french"),
        (
            "ligue 1",
            "ligue 1 mcdonalds",
            "ligue 1 mcdonald s",
            "coupe de france",
            "trophee des champions",
        ),
    ),
    (
        ("uefa", "europe", "europe uefa", "european"),
        (
            "champions league",
            "ucl",
            "europa league",
            "uel",
            "conference league",
            "europa conference league",
            "uecl",
            "uefa super cup",
            "uefa supercup",
        ),
    ),
)

NBA_TEAMS = (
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
)


def competition_words(value):
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    return re.sub(
        r"[^a-z0-9]+", " ", "".join(c for c in text if not unicodedata.combining(c))
    ).strip()


def is_osceola_magic(title):
    return bool(re.search(r"\bosceola magic\b", competition_words(title)))


def is_nba_event(league, title, context=""):
    """Accept NBA events and Osceola Magic games from the G League."""
    label = competition_words(league)
    metadata = competition_words(f"{league or ''} {context} {title}")
    if re.search(r"\b(?:wnba|ncaa\w*|2k|wnbl|nbl|academy)\b", metadata):
        return False
    osceola = is_osceola_magic(title)
    if re.search(r"\b(?:g league|gleague)\b", metadata):
        return osceola
    if label in ("", "basketball") and osceola:
        return True
    if re.search(r"\bcollege\b", metadata):
        return False
    if re.search(r"\bnba\b", metadata):
        return True
    # Older StreamFree entries sometimes omit the league. Two full NBA team
    # names identify the matchup without treating every basketball game as NBA.
    if label in ("", "basketball"):
        name = f" {competition_words(title)} "
        return sum(f" {team} " in name for team in NBA_TEAMS) >= 2
    return False


def is_major_football(league, title):
    """Identify the selected senior European competitions from provider labels."""
    label = competition_words(league)
    name = competition_words(title)
    if re.search(r"\b(?:u|under)\s*\d{1,2}s?\b|\b(?:youth|academy|reserves?)\b", f"{label} {name}"):
        return False
    if label in ("", "football", "soccer", "all soccer events") and ":" in str(title):
        label = competition_words(str(title).split(":", 1)[0])
    label = re.sub(
        r"\s+(?:qualifiers?|qualification|qualifying(?: round)?|group stage|league phase|"
        r"knockout stage|round of \d+|play offs?|playoffs?|quarter finals?|semi finals?|final)$",
        "",
        label,
    )
    for regions, competitions in MAJOR_FOOTBALL_COMPETITIONS:
        if label in competitions:
            return True
        if any(
            label.removeprefix(region + " ") in competitions
            or label.removesuffix(" " + region) in competitions
            for region in regions
        ):
            return True
    return False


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
    if sport == "basketball" and competition_words(league) in ("", "basketball"):
        league = "NBA G League" if is_osceola_magic(title) else "NBA"
    return {
        "id": hashlib.sha256(f"{provider}:{sport}:{identifier}".encode()).hexdigest()[:24],
        "provider": provider,
        "sport": sport,
        "title": str(title),
        "starts_at": starts_at,
        "league": str(league or "Football"),
        "page_url": PROVIDERS[provider],
        "major_competition": sport == "football" and is_major_football(league, title),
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
        if not isinstance(category, str):
            continue
        sport = {
            "Football": "football",
            "Basketball": "basketball",
            "American Football": "nfl",
        }.get(category)
        if sport is None:
            continue
        rows = group.get("streams")
        if not isinstance(rows, list):
            raise TypeError("Unexpected PPV.st category format")
        for row in rows:
            if not isinstance(row, dict) or row.get("always_live"):
                continue
            slug, title, league = row.get("uri_name"), row.get("name"), row.get("tag")
            if sport == "basketball" and not is_nba_event(league, title, str(slug or "")):
                continue
            if sport == "nfl" and league != "NFL":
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


def parse_streamfree(data, *, origin=STREAMFREE_ORIGIN):
    if not isinstance(data, dict) or not isinstance(data.get("streams"), list):
        raise TypeError("Unexpected stream listing response")
    result = []
    for row in data["streams"]:
        if not isinstance(row, dict) or not row.get("stream_key") or not row.get("name"):
            continue
        category = row.get("category")
        sport = {"soccer": "football", "basketball": "basketball", "football": "nfl"}.get(category)
        if sport is None:
            continue
        key = str(row["stream_key"])
        if sport == "basketball" and not is_nba_event(row.get("league"), row["name"], key):
            continue
        if sport == "nfl" and (row.get("league") != "NFL" or key.casefold() == "redzone"):
            continue
        result.append(
            event(
                "streamfree",
                key,
                row["name"],
                timestamp(row.get("match_timestamp")),
                row.get("league"),
                sport=sport,
                key=key,
                page_url=f"{origin}/player/{category}/{quote(key, safe='')}",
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
    """Parse public soccer, NBA and NFL schedule cards, retaining their channel links."""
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
            elif re.search(r"\b(?:basketball|nba|g league|gleague)\b", competition_words(label)):
                sport = "basketball"
            elif re.search(r"\bNFL\b", label, re.IGNORECASE):
                sport = "nfl"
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
                # NBA and NFL headings describe the US evening, even when every game
                # begins after midnight UK time. Soccer can begin in the morning.
                if kickoff.hour < 6 and (
                    sport in ("basketball", "nfl") or previous and previous.hour >= 18
                ):
                    day_offset = 1
                previous = kickoff
                start = datetime.combine(date + timedelta(days=day_offset), kickoff, tzinfo=zone)
                title = re.sub(
                    r"[⚽🏀🏈🏴\U0001F1E6-\U0001F1FF\U000E0020-\U000E007F\uFE0F]",
                    "",
                    title_node.get_text(" ", strip=True),
                )
                title = " ".join(title.split())
                league, sep, name = title.partition(" : ")
                if not sep:
                    name = title
                    league = (
                        "NFL"
                        if sport == "nfl"
                        else label.replace("⚽", "").replace("🏀", "").strip()
                    )
                if sport == "basketball" and not is_nba_event(league, name, label):
                    continue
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
                    match = matches[key]
                    known = {channel["url"] for channel in match["channels"]}
                    match["channels"].extend(c for c in channels if c["url"] not in known)
                    if (
                        sport == "football"
                        and not match["major_competition"]
                        and is_major_football(league, name)
                    ):
                        match.update(league=league, major_competition=True)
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


def parse_ak47live(text):
    """Parse the provider's public live M3U, grouping compatible channels by match."""
    if not text.lstrip("\ufeff\r\n ").startswith("#EXTM3U"):
        raise ValueError("Ak47Live did not return an M3U playlist")
    matches = {}
    metadata = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#EXTINF:"):
            metadata = line
        elif line and not line.startswith("#") and metadata:
            group_match = re.search(r'group-title="([^"]+)"', metadata, re.IGNORECASE)
            name_match = re.search(r'tvg-name="([^"]+)"', metadata, re.IGNORECASE)
            group = group_match[1].strip() if group_match else ""
            title = name_match[1].strip() if name_match else metadata.rsplit(",", 1)[-1].strip()
            metadata = None
            league = group.casefold()
            if is_nba_event(group, title):
                sport = "basketball"
            elif re.search(r"\bnfl\b", league):
                sport = "nfl"
            elif (
                is_major_football(group, title)
                or re.search(
                    r"\bsoccer\b|premier league|champions league|europa league|conference league|"
                    r"fa cup|efl cup|la liga|serie a|bundesliga|ligue 1|a-league|"
                    r"eredivisie|\bmls\b|\bcopa\b|friendly match|world cup",
                    league,
                )
                or league in ("football", "football soccer")
            ):
                sport = "football"
            else:
                continue
            url = public_https(line)
            if not url or not urlsplit(url).path.lower().endswith(".m3u8"):
                continue
            suffix = re.search(r"\s*-{2,}\s*(CH\s*\d+)\s*$", title, re.IGNORECASE)
            channel = suffix[1].upper() if suffix else ""
            title = title[: suffix.start()].strip() if suffix else title
            if not title:
                continue
            key = (sport, group.casefold(), title.casefold())
            match = matches.setdefault(
                key,
                event(
                    "ak47live",
                    str(key),
                    title,
                    None,
                    group,
                    sport=sport,
                    channels=[],
                    live_listing=True,
                ),
            )
            if url not in {source["url"] for source in match["channels"]}:
                label = channel or f"Source {len(match['channels']) + 1}"
                match["channels"].append({"url": url, "label": f"Ak47Live · {label}"})
    return list(matches.values())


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
        if exc.response.status_code == 451:
            return "Feed unavailable for legal reasons (HTTP 451)"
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
        origin = STREAMFREE_ORIGIN
        try:
            data = await fetch(client, f"{origin}/api/v1/streams")
        except httpx.RequestError:
            # Keep source lookup and watch links on the mirror that supplied the listing.
            origin = STREAMFREE_FALLBACK_ORIGIN
            data = await fetch(client, f"{origin}/api/v1/streams")
        return parse_streamfree(data, origin=origin)
    if provider == "daddylive":
        return parse_daddylive(await fetch(client, PROVIDERS[provider], as_json=False))
    if provider == "ak47live":
        feeds = await asyncio.gather(
            *(fetch(client, url, as_json=False) for url in AK47_FEEDS),
            return_exceptions=True,
        )
        matches = {}
        failures = []
        for feed in feeds:
            if isinstance(feed, Exception):
                failures.append(feed)
                continue
            try:
                rows = parse_ak47live(feed)
            except ValueError as exc:
                failures.append(exc)
                continue
            for row in rows:
                match = matches.setdefault(row["id"], row)
                if match is not row:
                    urls = {channel["url"] for channel in match["channels"]}
                    match["channels"].extend(c for c in row["channels"] if c["url"] not in urls)
        if failures and not matches:
            raise failures[0]
        return list(matches.values())
    raise ValueError("Unknown provider")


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
    category = {"football": "soccer", "basketball": "basketball", "nfl": "football"}[match["sport"]]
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
        elif parts.hostname in STREAMFREE_HOSTS and parts.path.startswith("/embed/"):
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
        data = await fetch(client, urljoin(match["page_url"], f"/api/v1/sources/{key}"))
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
            dict(channel, discovery_referer=PROVIDERS["daddylive"], daddylive=True)
            for channel in match.get("channels", [])[:64]
        ]
    elif provider == "ak47live":
        streams = [dict(channel, direct_hls=True) for channel in match.get("channels", [])]
    # The same iframe can be returned by several channels.
    unique = {}
    for stream in streams:
        unique.setdefault(stream["url"], stream)
    for stream in unique.values():
        stream["id"] = hashlib.sha256(stream["url"].encode()).hexdigest()[:24]
    return {"streams": list(unique.values()), "warnings": warnings, "page_url": match["page_url"]}
