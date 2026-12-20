import asyncio

import httpx
import pytest

from app.main import Catalog
from app.providers import (
    parse_frames,
    parse_fsl,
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
                {"stream_key": "nhl", "name": "NHL game", "category": "hockey"},
            ]
        }
    )
    soccer, basketball = rows
    assert soccer["sport"] == "football"
    assert soccer["page_url"] == "https://streamfree.top/player/soccer/shared-key"
    assert basketball["sport"] == "basketball"
    assert basketball["league"] == "NBA"
    assert basketball["starts_at"] == 1793228400
    assert basketball["page_url"] == "https://streamfree.top/player/basketball/shared-key"
    assert soccer["id"] != basketball["id"]


@pytest.mark.parametrize("structured", [False, True])
def test_catalog_loads_streamfree_basketball_and_resolves_its_player(structured):
    key = "charlotte-hornets-vs-washington-wizards"
    embed = f"https://strmfree.st/embed/basketball/{key}1080p"
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if request.url.host == "api.ppv.st":
            return httpx.Response(503)
        if request.url.host == "streamfree.top":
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
        return httpx.Response(200, text='<table><tbody id="myTable"></tbody></table>')

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            catalog = Catalog(client)
            listing = await catalog.listing()
            assert len(listing["matches"]) == 1
            match = listing["matches"][0]
            assert match["sport"] == "basketball"
            assert match["league"] == "NBA"
            assert listing["providers"][0]["error"] == "Provider returned HTTP 503"
            assert listing["providers"][1]["count"] == 1
            source = (await catalog.streams(match["id"]))["streams"][0]
            assert source["url"] == embed
            assert source["label"] == (
                "StreamFree · Source 1 · FHD" if structured else "StreamFree · Source 1"
            )
            assert source["discovery_url"] == (
                f"https://streamfree.top/embed/basketball/{key}1080p?autostart=1"
            )
            assert source["discovery_referer"] == (
                f"https://streamfree.top/player/basketball/{key}"
            )
            assert len(calls) == 5

    run(scenario())


def test_fsl_extracts_matches_and_only_known_channel_host():
    rows = parse_fsl("""<table><tbody id="myTable"><tr id="match" data-timestamp="1788607800000">
      <td class="leaguename">FA Cup</td><td class="event-title">Arsenal vs Chelsea</td>
      <td class="buttoncontainer"><a href="/sports/">Sports</a>
      <a href="http://127.0.0.1/admin">Local</a><a href="https://unrelated.example/">Ad</a></td>
      </tr></tbody></table>""")
    assert rows[0]["league"] == "FA Cup"
    assert rows[0]["starts_at"] == 1788607800
    assert rows[0]["channels"] == [
        {"label": "Sports", "url": "https://freestreams-live1g.pk/sports/"}
    ]


def test_fsl_layout_change_is_an_error_not_an_empty_success():
    with pytest.raises(ValueError):
        parse_fsl("<html>Please enable JavaScript</html>")


def test_fsl_repairs_misnested_div_in_real_listing_structure():
    rows = parse_fsl("""<table><tbody id="myTable"><tr id="one">
      <td><div><span class="leaguename">Premier League</span></td></div>
      <td class="event-title">Arsenal vs Chelsea</td>
      <td class="buttoncontainer"><a href="/channel/">Channel</a></td>
      </tr></tbody></table>""")
    assert len(rows) == 1
    assert rows[0]["title"] == "Arsenal vs Chelsea"
    assert len(rows[0]["channels"]) == 1


def test_frames_excludes_outside_article_chat_and_unsafe_urls():
    html = """<iframe src="https://ads.example/ad"></iframe><article>
    <iframe src="//player.example/watch"></iframe>
    <iframe src="https://group.chatango.com/"></iframe>
    <iframe src="javascript:alert(1)"></iframe></article>"""
    assert parse_frames(html, "https://freestreams-live1g.pk/channel/", "Channel") == [
        {"label": "Channel", "url": "https://player.example/watch"}
    ]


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
        if request.url.host == "streamfree.top":
            return httpx.Response(503)
        return httpx.Response(200, text='<table><tbody id="myTable"></tbody></table>')

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            catalog = Catalog(client)
            first, second = await asyncio.gather(catalog.listing(), catalog.listing())
            assert first is second
            assert len(first["matches"]) == 1
            (match,) = first["matches"]
            assert match["sport"] == "football"
            assert match["external_watch"] is True
            assert match["league"] == "Premier League"
            assert match["page_url"] == "https://ppv.st/live/pl/ars-che"
            assert first["providers"][1]["error"] == "Provider returned HTTP 503"
            assert (await catalog.streams(match["id"]))["streams"] == []
            assert len(calls) == 4  # External matches do not fetch a player.

    run(scenario())


def test_resolver_preserves_working_source_when_another_fails():
    def handler(request):
        if request.url.path == "/one":
            return httpx.Response(503)
        return httpx.Response(
            200,
            text='<article><iframe src="https://player.example/watch"></iframe></article>',
        )

    async def scenario():
        (match,) = parse_fsl("""<table id="myTable"><tr><td class="event-title">A vs B</td>
            <td class="buttoncontainer"><a href="/one">Source 1</a><a href="/two">Source 2</a>
            </td></tr></table>""")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            data = await resolve(client, match)
        assert len(data["streams"]) == 1
        assert data["streams"][0]["label"] == "Source 2"
        assert data["warnings"] == ["Source 1: Provider returned HTTP 503"]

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
            assert stream["discovery_url"] == (
                original["url"].replace("strmfree.st", "streamfree.top") + "?autostart=1"
            )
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
            "https://streamfree.top/embed/soccer/arsenal-vs-fleetwood-town1080p?autostart=1"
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
            {"streams": [{"stream_key": "lal-den", "category": "basketball", "name": "Lakers"}]}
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
        + category(
            "All Soccer Events ⚽", card("15:00", "⚽ Premier League : Arsenal vs Chelsea", 12)
        )
        + category(
            "NBA Basketball 🏀",
            card("23:00", "NBA : Portland vs Charlotte", 34)
            + card("02:00", "NBA : Lakers vs Nuggets", 56),
        )
        + category("NBA G League Basketball", card("23:00", "G League : Team A vs B", 78))
        + "</div>"
    )
    rows = parse_daddylive(html, now=datetime(2026, 12, 20, tzinfo=UTC))
    assert len(rows) == 3
    arsenal, _first, late = rows
    assert arsenal["title"] == "Arsenal vs Chelsea"
    assert late["starts_at"] == datetime(2026, 12, 20, 2, tzinfo=UTC).timestamp()
    assert len(late["channels"]) == 1

    async def scenario():
        async with httpx.AsyncClient() as client:
            result = await resolve(client, late)
        assert result["streams"][0]["url"] == "https://dlstreams.pk/watch.php?id=56"

    run(scenario())
