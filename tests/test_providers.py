import asyncio

import httpx
import pytest

from app.main import Catalog
from app.providers import (
    AK47_FEEDS,
    failure,
    is_major_football,
    load_provider,
    parse_ak47live,
    parse_ppv,
    parse_streamfree,
    public_https,
    resolve,
)


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "http://example.com/player",
        "https://127.0.0.1/player",
        "https://localhost/a",
        "https://192.168.1.1",
        "https://[::1]/",
        "https://test.local/a",
        "https://user:password@example.com/",
        "https://example.com:8000/",
        "//example.com",
        "https://good.com\\@127.0.0.1/",
        "https://example.com/\nscript",
        None,
    ],
)
def test_rejects_unsafe_browser_destinations(url):
    assert public_https(url) is None


def test_keeps_https_embed_query():
    url = "https://player.example.com/embed?id=abc&token=xyz"
    assert public_https(url) == url


def ppv_feed(category, *rows):
    return {"success": True, "streams": [{"category": category, "streams": list(rows)}]}


def test_ppv_lists_nba_games_with_links_to_the_public_site():
    game = {
        "name": "Charlotte Hornets vs. Boston Celtics",
        "uri_name": "nba/2026-12-02/cha-bos",
        "starts_at": 1796257800,
        "tag": "NBA",
        "iframe": "https://embed.example/cha-bos",
    }
    (match,) = parse_ppv(
        ppv_feed(
            "Basketball",
            game,
            dict(game, tag="College Basketball", uri_name="cbb/other"),
            dict(game, always_live=True),
            dict(game, uri_name="https://example.com"),
            dict(game, uri_name="../../vip"),
        )
    )
    assert match["sport"] == "basketball"
    assert match["league"] == "NBA"
    assert match["starts_at"] == 1796257800
    assert match["external_watch"] is True
    assert match["page_url"] == "https://ppv.st/live/nba/2026-12-02/cha-bos"
    assert "sources" not in match


def test_ppv_lists_nfl_games_and_excludes_college_and_always_live_channels():
    game = {
        "name": "Los Angeles Rams at Seattle Seahawks",
        "uri_name": "nfl/2026-12-25/lar-sea",
        "starts_at": 1798247700,
        "tag": "NFL",
    }
    (match,) = parse_ppv(
        ppv_feed(
            "American Football",
            game,
            dict(game, tag="College Football", uri_name="cfb/other"),
            dict(game, always_live=True, uri_name="nfl/redzone"),
        )
    )
    assert match["sport"] == "nfl"
    assert match["league"] == "NFL"
    assert match["starts_at"] == 1798247700
    assert match["external_watch"] is True
    assert match["page_url"] == "https://ppv.st/live/nfl/2026-12-25/lar-sea"


@pytest.mark.parametrize(
    ("league", "title", "expected"),
    [
        ("Premier League", "Arsenal vs Chelsea", True),
        ("England - Premier League", "Arsenal vs Chelsea", True),
        ("UEFA - Champions League", "Arsenal vs Bayern", True),
        ("Europe - UEFA Champions League Qualification", "Arsenal vs Bayern", True),
        ("English FA Cup", "Arsenal vs Chelsea", True),
        ("England - EFL Cup (Carabao Cup)", "Arsenal vs Chelsea", True),
        ("Carling Cup", "Arsenal vs Chelsea", True),
        ("Spain - La Liga EA Sports", "Barcelona vs Real Madrid", True),
        ("Italy - Serie A", "Inter vs Milan", True),
        ("Germany - Bundesliga", "Bayern vs Dortmund", True),
        ("France - Ligue 1 McDonald's", "PSG vs Marseille", True),
        ("UEFA Europa League", "Roma vs Lazio", True),
        ("UEFA Conference League", "Team A vs Team B", True),
        ("England - EFL Trophy", "Notts County vs Blackpool", True),
        ("Italy - Supercoppa Italiana", "Inter vs Milan", True),
        ("Football", "UEFA Champions League: Team A vs Team B", True),
        ("England - EFL Trophy", "Wycombe vs Arsenal U21", False),
        ("FA Cup", "Arsenal Under-19 vs Chelsea", False),
        ("Premier League 2", "Arsenal vs Chelsea", False),
        ("UEFA Youth League", "Arsenal vs Milan", False),
        ("Turkish Süper Lig", "Team A vs Team B", False),
        ("Turkey - Turkish Cup", "Team A vs Team B", False),
        ("Indian Super League", "Team A vs Team B", False),
        ("Egyptian Premier League", "Team A vs Team B", False),
        ("AFC Champions League Elite", "Team A vs Team B", False),
        ("Brazil - Serie A", "Team A vs Team B", False),
        ("2. Bundesliga", "Team A vs Team B", False),
        ("Soccer", "Team A vs Team B", False),
    ],
)
def test_major_football_competition_filter(league, title, expected):
    assert is_major_football(league, title) is expected


def test_nba_special_events_and_other_basketball_competitions():
    events = [
        ("NBA", "Los Angeles Lakers vs Denver Nuggets"),
        ("NBA All-Star Weekend", "Slam Dunk Contest"),
        ("NBA All-Star", "Three-Point Contest"),
        ("NBA", "All-Star Game"),
        ("NCAA Men's Basketball", "Team A vs Team B"),
        ("NCAA Women's Basketball", "Team C vs Team D"),
        ("NBA G League", "Team E vs Team F"),
        ("WNBA", "All-Star Game"),
        ("Euroleague", "All-Star Game"),
        ("", "Miami Heat vs Atlanta Hawks"),
        ("", "Unknown Team A vs Unknown Team B"),
        ("NBA G League", "Osceola Magic vs College Park Skyhawks"),
        ("NBA G League", "Wisconsin Herd vs Salt Lake City Stars"),
        ("G-League", "College Park Skyhawks vs Osceola Magic"),
        ("", "Osceola Magic vs College Park Skyhawks"),
        ("NCAA Women's Basketball", "Osceola Magic vs Team A"),
    ]
    rows = [
        {"stream_key": str(i), "name": title, "category": "basketball", "league": league}
        for i, (league, title) in enumerate(events)
    ]
    accepted = parse_streamfree({"streams": rows})
    assert [row["key"] for row in accepted] == ["0", "1", "2", "3", "9", "11", "13", "14"]
    assert accepted[-1]["league"] == "NBA G League"
    all_star = {"name": "Slam Dunk Contest", "tag": "All-Star", "uri_name": "nba/slam-dunk"}
    osceola = {
        "name": "Osceola Magic vs College Park Skyhawks",
        "tag": "NBA G League",
        "uri_name": "nba-g-league/osceola-college-park",
    }
    other = dict(
        osceola, name="College Park Skyhawks vs Austin Spurs", uri_name="nba-g-league/other"
    )
    match, magic = parse_ppv(ppv_feed("Basketball", all_star, osceola, other))
    assert match["title"] == "Slam Dunk Contest"
    assert magic["title"] == osceola["name"]
    assert magic["sport"] == "basketball"


def test_streamfree_mixed_feed_keeps_soccer_and_basketball_separate():
    rows = parse_streamfree(
        {
            "streams": [
                {
                    "stream_key": "shared-key",
                    "name": "Arsenal vs Chelsea",
                    "category": "soccer",
                },
                {
                    "stream_key": "shared-key",
                    "name": "Miami Heat vs Atlanta Hawks",
                    "category": "basketball",
                    "match_timestamp": 1793228400,
                },
                {"stream_key": "nfl", "name": "NFL game", "category": "football"},
                {
                    "stream_key": "shared-key",
                    "name": "Rams vs Seahawks",
                    "category": "football",
                    "league": "NFL",
                },
                {
                    "stream_key": "college",
                    "name": "College game",
                    "category": "football",
                    "league": "NCAAF",
                },
                {
                    "stream_key": "redzone",
                    "name": "RedZone",
                    "category": "football",
                    "league": "NFL",
                },
                {"stream_key": "nhl", "name": "NHL game", "category": "hockey"},
            ]
        }
    )
    soccer, basketball, nfl = rows
    assert soccer["sport"] == "football"
    assert soccer["page_url"] == "https://strmfree.st/player/soccer/shared-key"
    assert basketball["sport"] == "basketball"
    assert basketball["league"] == "NBA"
    assert basketball["starts_at"] == 1793228400
    assert basketball["page_url"] == "https://strmfree.st/player/basketball/shared-key"
    assert nfl["sport"] == "nfl"
    assert nfl["league"] == "NFL"
    assert nfl["page_url"] == "https://strmfree.st/player/football/shared-key"
    assert len({match["id"] for match in rows}) == 3


@pytest.mark.parametrize("structured", [False, True])
@pytest.mark.parametrize("primary_online", [True, False])
def test_catalog_loads_streamfree_basketball_and_resolves_its_player(structured, primary_online):
    key = "charlotte-hornets-vs-washington-wizards"
    embed = f"https://strmfree.pk/embed/basketball/{key}1080p"
    active_host = "strmfree.st" if primary_online else "strmfree.pk"
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if request.url.host == "api.ppv.st":
            return httpx.Response(503)
        if request.url.host == "streamfree.top" or (
            request.url.host == "strmfree.st" and not primary_online
        ):
            raise httpx.ConnectError("DNS lookup failed", request=request)
        if request.url.host == active_host:
            if request.url.path == "/api/v1/streams":
                assert not request.url.query
                return httpx.Response(
                    200,
                    json={
                        "streams": [
                            {
                                "stream_key": key,
                                "name": "Charlotte Hornets vs Washington Wizards",
                                "category": "basketball",
                                "league": "NBA",
                            }
                        ]
                    },
                )
            assert request.url.path == f"/api/v1/sources/{key}"
            return httpx.Response(
                200,
                json={"sources": [{"url": embed, "quality": "FHD"}] if structured else [embed]},
            )
        if request.url.host == "dlstreams.pk":
            return httpx.Response(200, text='<div class="schedule__day"></div>')
        assert str(request.url) in AK47_FEEDS
        return httpx.Response(200, text="#EXTM3U\n")

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            catalog = Catalog(client)
            listing = await catalog.listing()
            assert len(listing["matches"]) == 1
            match = listing["matches"][0]
            assert match["sport"] == "basketball"
            assert match["league"] == "NBA"
            assert listing["providers"][2]["error"] == "Provider returned HTTP 503"
            assert listing["providers"][1]["count"] == 1
            source = (await catalog.streams(match["id"]))["streams"][0]
            assert source["url"] == embed
            assert source["label"] == (
                "StreamFree · Source 1 · FHD" if structured else "StreamFree · Source 1"
            )
            assert source["discovery_url"] == (
                f"https://{active_host}/embed/basketball/{key}1080p?autostart=1"
            )
            assert source["discovery_referer"] == (f"https://{active_host}/player/basketball/{key}")
            assert len(calls) == (6 if primary_online else 7)

    run(scenario())


def test_ak47live_reports_blocked_feed_when_backup_is_empty():
    def handler(request):
        if str(request.url) == AK47_FEEDS[0]:
            return httpx.Response(451)
        assert str(request.url) == AK47_FEEDS[1]
        return httpx.Response(200, text="#EXTM3U\n")

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(httpx.HTTPStatusError) as exc:
                await load_provider(client, "ak47live")
            assert failure(exc.value) == "Feed unavailable for legal reasons (HTTP 451)"

    run(scenario())


def test_catalog_partial_failure_and_cache():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if request.url.host == "api.ppv.st":
            assert request.url.path == "/api/streams"
            return httpx.Response(
                200,
                json=ppv_feed(
                    "Football",
                    {
                        "uri_name": "pl/ars-che",
                        "name": "Arsenal vs Chelsea",
                        "tag": "Premier League",
                    },
                ),
            )
        if request.url.host == "strmfree.st":
            return httpx.Response(503)
        if request.url.host == "dlstreams.pk":
            return httpx.Response(200, text='<div class="schedule__day"></div>')
        assert str(request.url) in AK47_FEEDS
        return httpx.Response(200, text="#EXTM3U\n")

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            catalog = Catalog(client)
            first, second = await asyncio.gather(catalog.listing(), catalog.listing())
            assert first is second
            assert [provider["id"] for provider in first["providers"]] == [
                "ak47live",
                "streamfree",
                "ppv",
                "daddylive",
            ]
            assert len(first["matches"]) == 1
            (match,) = first["matches"]
            assert match["sport"] == "football"
            assert match["external_watch"] is True
            assert match["league"] == "Premier League"
            assert match["page_url"] == "https://ppv.st/live/pl/ars-che"
            assert first["providers"][1]["error"] == "Provider returned HTTP 503"
            assert (await catalog.streams(match["id"]))["streams"] == []
            assert len(calls) == 5  # External matches do not fetch a player.

    run(scenario())


def test_streamfree_with_no_live_sources_does_not_invent_a_player():
    async def scenario():
        match = parse_streamfree(
            {"streams": [{"name": "Arsenal vs Chelsea", "stream_key": "one", "category": "soccer"}]}
        )[0]
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"sources": []}))
        async with httpx.AsyncClient(transport=transport) as client:
            assert (await resolve(client, match))["streams"] == []

    run(scenario())


def test_streamfree_quality_sources_keep_both_players_and_reject_invalid_urls():
    async def scenario():
        match = parse_streamfree(
            {"streams": [{"name": "Arsenal vs Chelsea", "stream_key": "one", "category": "soccer"}]}
        )[0]
        embeds = [
            {"quality": "FHD", "url": "https://strmfree.st/embed/soccer/one1080p"},
            {"quality": "SD", "url": "https://strmfree.st/embed/soccer/one540p"},
            "https://player.example/legacy",
            {"quality": "HD", "url": "https://127.0.0.1/private"},
            {"quality": "HD", "url": "javascript:alert(1)"},
            {"quality": "HD"},
            {"url": {"url": "https://player.example/nested"}},
            None,
            42,
        ]
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json={"sources": embeds})
        )
        async with httpx.AsyncClient(transport=transport) as client:
            data = await resolve(client, match)
        first, second, legacy = data["streams"]
        assert first["label"] == "StreamFree · Source 1 · FHD"
        assert second["label"] == "StreamFree · Source 2 · SD"
        for stream, original in zip((first, second), embeds[:2]):
            assert stream["url"] == original["url"]
            assert stream["discovery_url"] == (original["url"] + "?autostart=1")
            assert stream["discovery_referer"] == match["page_url"]
            assert len(stream["id"]) == 24
        assert first["id"] != second["id"]
        assert legacy["url"] == embeds[2]
        assert legacy["label"] == "StreamFree · Source 3"
        assert "discovery_url" not in legacy
        assert data["warnings"] == []

    run(scenario())


def test_streamfree_uses_own_mirror_and_autoplay_for_discovery():
    async def scenario():
        match = parse_streamfree(
            {
                "streams": [
                    {
                        "name": "Arsenal vs Fleetwood Town",
                        "stream_key": "arsenal-vs-fleetwood-town",
                        "category": "soccer",
                    }
                ]
            }
        )[0]
        embeds = [
            "https://strmfree.st/embed/soccer/arsenal-vs-fleetwood-town1080p",
            "https://strmfree.st/embed/soccer/arsenal-vs-fleetwood-town1080p2?token=one&token=two&autostart=0",
            "https://external.example/watch",
            "https://127.0.0.1/private",
        ]
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json={"sources": embeds})
        )
        async with httpx.AsyncClient(transport=transport) as client:
            data = await resolve(client, match)
        first, second, external = data["streams"]
        assert first["url"] == embeds[0]
        assert first["discovery_url"] == (
            "https://strmfree.st/embed/soccer/arsenal-vs-fleetwood-town1080p?autostart=1"
        )
        assert first["discovery_referer"] == match["page_url"]
        assert second["discovery_url"].endswith("?token=one&token=two&autostart=1")
        assert external["url"] == embeds[2]
        assert "discovery_url" not in external
        assert data["warnings"] == []

    run(scenario())


@pytest.mark.parametrize(
    ("api", "message"),
    [
        ([], "0 direct sources"),
        ([{"url": "https://example.org/offline", "live": False}], "none are live"),
        (None, "HTTP 503"),
    ],
)
def test_streamfree_checks_match_page_when_direct_api_cannot_supply_video(api, message):
    page = """<script>
    const STREAM_KEY = "lal-den";
    const CATEGORY = "basketball";
    const IFRAME_URL = "";
    const INITIAL_SOURCES = [];
    const BACKUP_SOURCES = [{"name":"NBA TV","quality":"HD","url":"https://player.example/hd"},{"name":"Away","quality":"SD","url":"https://player.example/sd?x=1&x=2"},{"url":"https://127.0.0.1/private"},{"url":"javascript:alert(1)"},{"url":"https://player.example/hd"}];
    </script>"""

    def handle(request):
        if request.url.path == "/api/v1/sources/lal-den":
            if api is None:
                return httpx.Response(503)
            return httpx.Response(200, json={"sources": api})
        assert request.url.path == "/player/basketball/lal-den"
        return httpx.Response(200, text=page)

    async def scenario():
        (match,) = parse_streamfree(
            {
                "streams": [
                    {
                        "stream_key": "lal-den",
                        "category": "basketball",
                        "name": "Lakers",
                        "league": "NBA",
                    }
                ]
            }
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            result = await resolve(client, match)
        assert message in result["warnings"][0]
        first, second = result["streams"]
        assert first["label"] == "StreamFree · Backup 1 · NBA TV · HD"
        assert second["label"] == "StreamFree · Backup 2 · Away · SD"
        assert second["url"] == "https://player.example/sd?x=1&x=2"
        assert first["id"] != second["id"]
        assert all(
            s["backup"] and s["discovery_referer"] == match["page_url"] and "discovery_url" not in s
            for s in result["streams"]
        )

    run(scenario())


def test_streamfree_only_uses_announced_players_for_the_selected_match(monkeypatch):
    from app.providers import streamfree_page_sources

    monkeypatch.setattr("app.providers.time.time", lambda: 1000)
    page = """
    const STREAM_KEY = "game";
    const CATEGORY = "soccer";
    const INITIAL_SOURCES = runSomething();
    const IFRAME_URL = "https://player.example/main";
    const BACKUP_SOURCES = [{"url":"https://player.example/backup"}];
    """
    match = {"key": "game", "sport": "football", "starts_at": 1121}
    assert streamfree_page_sources(page, match) == (["https://player.example/main"], [])
    match["starts_at"] = 1120
    assert streamfree_page_sources(page, match)[1] == [{"url": "https://player.example/backup"}]
    assert streamfree_page_sources(page, dict(match, key="other")) == ([], [])
    assert streamfree_page_sources(page, dict(match, sport="basketball")) == ([], [])
    nfl_page = page.replace('CATEGORY = "soccer"', 'CATEGORY = "football"')
    assert streamfree_page_sources(nfl_page, dict(match, sport="nfl")) == (
        ["https://player.example/main"],
        [{"url": "https://player.example/backup"}],
    )
    assert streamfree_page_sources(nfl_page, match) == ([], [])


def test_daddylive_public_schedule_filters_nba_and_soccer_and_rolls_over_midnight():
    from datetime import UTC, datetime

    from app.providers import parse_daddylive

    def card(time, title, channel):
        return f"""<div class="schedule__event"><span class="schedule__time">{time}</span>
        <span class="schedule__eventTitle">{title}</span><div class="schedule__channels">
        <a href="/watch.php?id={channel}">Channel {channel}</a>
        <a href="https://elsewhere.example/watch.php?id=9">Ad</a><a href="/watch.php?id=00">Chat</a>
        </div></div>"""

    def category(name, cards):
        return (
            f'<div class="schedule__category"><span class="card__meta">{name}</span>{cards}</div>'
        )

    html = (
        '<div class="schedule__day"><span class="schedule__dayTitle">'
        "Saturday 19th Dec 2026 - Schedule Time UK GMT</span>"
        + category("All Soccer Events ⚽", card("15:00", "Soccer : Arsenal vs Chelsea", 11))
        + category(
            "All Soccer Events ⚽", card("15:00", "⚽ Premier League : Arsenal vs Chelsea", 12)
        )
        + category(
            "NBA Basketball 🏀",
            card("23:00", "NBA : Portland vs Charlotte", 34)
            + card("02:00", "NBA : Lakers vs Nuggets", 56),
        )
        + category("NBA G League Basketball", card("23:00", "G League : Team A vs B", 78))
        + category(
            "G-League 🏀", card("23:00", "G League : Osceola Magic vs College Park Skyhawks", 83)
        )
        + category("Men's College Basketball", card("23:00", "NCAAB : Team A vs B", 79))
        + category("Women's College Basketball", card("23:00", "NCAA : Team C vs D", 80))
        + category("NBA All-Star Weekend 🏀", card("23:30", "NBA : Slam Dunk Contest", 81))
        + category("England - EFL Trophy ⚽", card("19:00", "Wycombe vs Arsenal U21", 82))
        + category("Am. Football (NFL) 🏈", card("01:00", "🏈 NFL : Rams vs Seahawks", 90))
        + category("Am. Football (NCAAF) 🏈", card("21:00", "College : Team C vs D", 91))
        + "</div>"
    )
    rows = parse_daddylive(html, now=datetime(2026, 12, 20, tzinfo=UTC))
    assert len(rows) == 7
    arsenal, _first, late, magic, all_star, youth, nfl = rows
    assert arsenal["title"] == "Arsenal vs Chelsea"
    assert arsenal["major_competition"]
    assert arsenal["league"] == "Premier League"
    assert len(arsenal["channels"]) == 2
    assert all_star["title"] == "Slam Dunk Contest"
    assert all_star["sport"] == "basketball"
    assert magic["title"] == "Osceola Magic vs College Park Skyhawks"
    assert magic["sport"] == "basketball"
    assert youth["title"] == "Wycombe vs Arsenal U21"
    assert not youth["major_competition"]
    assert late["starts_at"] == datetime(2026, 12, 20, 2, tzinfo=UTC).timestamp()
    assert len(late["channels"]) == 1
    assert nfl["title"] == "Rams vs Seahawks"
    assert nfl["sport"] == "nfl"
    assert nfl["league"] == "NFL"
    assert nfl["starts_at"] == datetime(2026, 12, 20, 1, tzinfo=UTC).timestamp()
    assert nfl["channels"] == [
        {"url": "https://dlstreams.pk/watch.php?id=90", "label": "DaddyLive · Channel 90"}
    ]

    async def scenario():
        async with httpx.AsyncClient() as client:
            result = await resolve(client, late)
        assert result["streams"][0]["url"] == "https://dlstreams.pk/watch.php?id=56"

    run(scenario())


def test_daddylive_nba_heading_with_only_after_midnight_matches():
    from datetime import UTC, datetime

    from app.providers import parse_daddylive

    html = """<div class="schedule__day">
    <span class="schedule__dayTitle">Monday 21st Dec 2026 - Schedule Time UK GMT</span>
    <div class="schedule__category"><span class="card__meta">NBA Basketball</span>
      <div class="schedule__event"><span class="schedule__time">00:30</span>
        <span class="schedule__eventTitle">NBA : Chicago Bulls vs Miami Heat</span>
        <div class="schedule__channels"><a href="/watch.php?id=7">NBA League Pass</a></div>
      </div>
    </div>
    <div class="schedule__category"><span class="card__meta">All Soccer Events ⚽</span>
      <div class="schedule__event"><span class="schedule__time">05:55</span>
        <span class="schedule__eventTitle">Football : Team A vs Team B</span>
        <div class="schedule__channels"><a href="/watch.php?id=8">Sports</a></div>
      </div>
    </div>
    </div>"""
    nba, soccer = parse_daddylive(html, now=datetime(2026, 12, 21, tzinfo=UTC))
    assert nba["starts_at"] == datetime(2026, 12, 22, 0, 30, tzinfo=UTC).timestamp()
    assert soccer["starts_at"] == datetime(2026, 12, 21, 5, 55, tzinfo=UTC).timestamp()


def test_ak47live_groups_public_hls_channels_and_filters_sports():
    rows = parse_ak47live("""#EXTM3U
#EXTINF:-1 group-title="NBA Basketball" tvg-name="Boston vs Detroit --- CH 1",Boston vs Detroit --- CH 1
http://video.example/boston.m3u8
#EXTINF:-1 group-title="NBA Basketball" tvg-name="Boston vs Detroit --- CH 2",Boston vs Detroit --- CH 2
#EXTVLCOPT:http-referrer=https://example.com/
https://video.example/boston2.m3u8
#EXTINF:-1 group-title="NBA Basketball",Boston vs Detroit --- CH 3
https://video.example/boston3.m3u8
#EXTINF:-1 group-title="NBA Basketball",Boston vs Detroit --- CH 4
https://localhost/private.m3u8
#EXTINF:-1 group-title="Premier League",Arsenal vs Chelsea
https://video.example/arsenal.m3u8
#EXTINF:-1 group-title="NFL Football",Arizona vs Seattle
https://video.example/nfl.m3u8
#EXTINF:-1 group-title="NCAA American Football",Team A vs Team B
https://video.example/ncaa-football.m3u8
#EXTINF:-1 group-title="NCAA Basketball",Missouri vs Illinois
https://video.example/college.m3u8
#EXTINF:-1 group-title="NBA All-Star Weekend",Three-Point Contest
https://video.example/all-star.m3u8
#EXTINF:-1 group-title="NBA G League",College Park Skyhawks vs Osceola Magic
https://video.example/osceola.m3u8
#EXTINF:-1 group-title="NBA G League",Austin Spurs vs College Park Skyhawks
https://video.example/other-g-league.m3u8
#EXTINF:-1 group-title="Carabao Cup",Arsenal vs Tottenham
https://video.example/cup.m3u8
""")
    nba, soccer, nfl, all_star, magic, cup = rows
    assert nba["title"] == "Boston vs Detroit"
    assert nba["sport"] == "basketball"
    assert nba["starts_at"] is None
    assert nba["live_listing"] is True
    assert nba["channels"] == [
        {"url": "https://video.example/boston2.m3u8", "label": "Ak47Live · CH 2"},
        {"url": "https://video.example/boston3.m3u8", "label": "Ak47Live · CH 3"},
    ]
    assert soccer["title"] == "Arsenal vs Chelsea"
    assert soccer["sport"] == "football"
    assert soccer["major_competition"]
    assert nfl["title"] == "Arizona vs Seattle"
    assert nfl["sport"] == "nfl"
    assert nfl["channels"] == [
        {"url": "https://video.example/nfl.m3u8", "label": "Ak47Live · Source 1"}
    ]
    assert all_star["sport"] == "basketball"
    assert magic["sport"] == "basketball"
    assert magic["title"] == "College Park Skyhawks vs Osceola Magic"
    assert cup["sport"] == "football"
    assert cup["major_competition"]


@pytest.mark.parametrize("second_valid", [True, False])
def test_ak47live_merges_feeds_and_keeps_a_working_feed_on_failure(second_valid):
    def handler(request):
        if str(request.url) == AK47_FEEDS[0]:
            return httpx.Response(
                200,
                text="""#EXTM3U
#EXTINF:-1 group-title="NBA Basketball",Boston vs Detroit --- CH 1
https://video.example/one.m3u8
""",
            )
        if second_valid:
            return httpx.Response(
                200,
                text="""#EXTM3U
#EXTINF:-1 group-title="NBA Basketball",Boston vs Detroit --- CH 1
https://video.example/one.m3u8
#EXTINF:-1 group-title="NBA Basketball",Boston vs Detroit --- CH 2
https://video.example/two.m3u8
""",
            )
        return httpx.Response(503)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            (match,) = await load_provider(client, "ak47live")
            result = await resolve(client, match)
        assert len(result["streams"]) == (2 if second_valid else 1)
        assert all(source["direct_hls"] for source in result["streams"])
        assert result["warnings"] == []

    run(scenario())
