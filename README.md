# Matchday

A personal football, NBA and NFL viewer using Python, FastAPI, uv, and a native HTML video player.
Provider pages are never embedded in the viewing browser. Python discovers an HLS stream in an
isolated Chromium session, then relays its playlists and video data to the local player.

## Deploy from Git and run in the background

Each platform has an installer and commands to start, stop, update, and follow the service logs.
Choose the guide for your host.

- [macOS on a MacBook Air with native uv and launchd](deploy/macos.md)
- [Ubuntu with native uv and systemd](deploy/ubuntu.md)
- [AlmaLinux/RHEL 9 with rootless Podman and systemd](deploy/almalinux.md)

The [deployment overview](deploy/README.md) includes Git instructions. For a work laptop using Windows OpenVPN, read the
[WSL/VPN guide](deploy/wsl-vpn.md) for how Windows routes video traffic. The host must be awake
and running while you watch.

## Run

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run from this folder:

```sh
uv sync
uv run python -m app.setup_browser
# Local laptop/WSL only: no login, listening on localhost.
export MATCHDAY_AUTH_ENABLED=false
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** in Chrome. Python 3.12+ is required; uv can install Python if needed.
The browser setup is a one-time step for video discovery. It also verifies that Chromium can launch.
Discovery uses full Chromium in headless mode, including its built-in PDF support; the lightweight
headless shell can incorrectly trigger player compatibility checks. StreamFree embeds use the
current page's mirror, referrer, and autoplay setting so discovery starts the same way as its player.
Its advertising script and ad iframe are skipped during discovery to avoid delaying video startup.
On minimal Debian/Ubuntu hosts it can extract commonly missing libraries into `.runtime/` without
sudo. These files stay on the Python host, are ignored by Git, and are used only by the discovery
browser. It is separate from the browser you use to watch. If your host needs additional system libraries:

```sh
uv run playwright install --with-deps chromium
```

If upgrading an older running copy, stop and restart uvicorn after `uv sync`, then hard-refresh
Chrome (Ctrl+Shift+R). The server now blocks all frames with its content security policy.

## Login

The app **enables login by default**. The Mac laptop installer explicitly turns it off for
`127.0.0.1`. To use the same setting on a local laptop/WSL instance, bind to `127.0.0.1` and
set `MATCHDAY_AUTH_ENABLED=false`. No username or password is needed in that mode.
Set `MATCHDAY_AUTH_ENABLED=true` on Ubuntu and configure `MATCHDAY_USERNAME` and `MATCHDAY_PASSWORD`.
Changes take effect after restarting the app. Accepted switch values are `true`/`false` or `1`/`0`
(case-insensitive). An invalid value prevents startup rather than silently disabling protection.

When enabled, every route requires the browser's HTTP Basic login, including static files, APIs,
video playlists/segments, and API documentation. Missing credentials return 503 without serving the
app. Username must not contain a colon. Use a long, unique password. For systemd, configure these
values in `/etc/matchday.env`, restrict the file with `sudo chmod 600 /etc/matchday.env`, and restart.
See [the setup steps](deploy/README.md#login-configuration). The service template defaults to login
being enabled; an explicit environment-file setting overrides it. Do not disable login on a public
listener. Cross-site playback-request checks remain active in both modes.
Credentials are checked locally and never forwarded to streaming providers.

Basic Auth is a small single-account gate, not a complete defense against attacks or brute force.
Use HTTPS (for example Tailscale Serve) or an SSH tunnel: plain HTTP exposes the reusable credentials.
Browsers can remember Basic credentials, so it may not prompt on every reload and there is no
reliable in-app logout button. Use a private window for a separate session; changing the password
and restarting the server revokes the old credentials. See [MDN's authentication guide](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Authentication).

## Watching

On the **Arsenal** or **All football** tab, choose **Watch live** beside
[CBS Sports Golazo Network](https://www.cbssports.com/watch/cbs-sports-golazo-network).
This free U.S. channel carries select live games, highlights and analysis. Its programming
is independent of the schedule filters. The channel does not guarantee coverage of a
particular match. You can also select it from **Switch match** while watching football.

Matchday reads the live playlist published on the CBS watch page only when you start the
channel. It uses the same video player, buffer settings and health display as other in-app
streams. The channel can start even if fixture providers are unavailable. Broadcast ads
may play. If the feed is unavailable, **Visit provider website** opens the CBS player.

Choose **NFL** for professional American football games, with Seattle Seahawks listings
highlighted at the top. The schedule groups available matches by provider in priority order
on every sport tab. Ak47Live comes first, followed by StreamFree, PPV.st and DaddyLive.
The provider filter narrows the schedule to a single provider.

The **NBA** tab accepts NBA games and NBA-branded events such as All-Star weekend,
the three-point contest and slam dunk contest, plus Osceola Magic G League games.
College basketball, the WNBA, other G League teams' games and other basketball competitions
are excluded.
**All football** focuses on the Premier League, La Liga, Serie A, Bundesliga, Ligue 1,
the UEFA Champions League, Europa League, Conference League and major senior domestic
cups in the five countries. English cups include the FA Cup, EFL Cup (Carabao/Carling Cup),
EFL Trophy and Community Shield. Youth and reserve fixtures, including U19 and U21 teams
playing in senior cups, are excluded. The **Arsenal** tab finds Arsenal listings by team name.

StreamFree, PPV.st and DaddyLive list soccer, NBA and NFL games. PPV.st replaces the closed Streamed feed.
Its **Watch on PPV.st** links open the match on the provider's site in a new tab.
Select **DaddyLive (experimental)** in the provider filter to find its scheduled matches and advertised
channel choices. Each channel uses the normal discovery and relay process. In-app playback is experimental. A listed channel
may still fail to provide a compatible video feed. **Open channel on DaddyLive** opens
the selected channel page if you choose to visit it.
The discovery browser tries the selected channel's advertised public player pages within
the existing playback deadline. It verifies an HLS media playlist and a complete video
segment before accepting a feed. A provider's denied media request is reported as an error.
The NBA schedule treats after-midnight UK times as part of the previous US evening.

Select **Ak47Live** to browse football, NBA and NFL entries from its public M3U playlists.
These are live listings without scheduled kickoff times. Matchday accepts compatible
HTTPS HLS entries and checks the video before opening it in the existing player.
Matches available only through unsupported streams will be absent. Ak47Live uses the
same configurable buffering and server segment cache as other in-app sources.

For in-app streams, select **Watch** on a match card to reveal the player and select a source.
Source lookup has a 20-second request limit with a live countdown, followed by video loading.
Choose **Theater mode** under the video to fill the Watch Room width within the page,
with the source controls and video health below. Click it again for the normal layout.
The browser remembers this choice when local storage is available. Resizing keeps the
current video and its buffer.
**Switch match** lists other in-app games for the current sport from the loaded schedule,
including games outside the team or search filter. Changing games starts a new stream.
Use the video's own controls for play, volume and fullscreen.
Reload obtains a fresh media URL; Next source tries a different provider source. The provider and
selected source remain visible in the Watch Room. Stop ends playback in the viewing browser.
With hls.js, the default playback target is 2 minutes 30 seconds behind the provider, with
a catch-up threshold of 3 minutes. Short live playlists bring the target closer to live.
The server prefetches complete live video segments from the playlists the player requests.
Three parallel downloads, a temporary disk cache and a rolling history of consecutive cached
segments help reduce the pauses caused by one slow delivery. The history can extend a simple
live playlist as the provider's older segments expire. The browser keeps its existing delay
and forward-buffer settings. Encrypted, byte-range, and low-latency playlists use the compatible
relay behavior, and complex playlists retain their original timing and tags.

The player aims for 18 seconds of consecutive playable video before starting. This is a
quantity of video, so a fast connection may fill it in a few seconds. Press Play to skip
the wait. The player gives up waiting about 15 seconds after video first becomes playable.
It keeps downloading during playback, targeting up to 3 minutes ahead. When the stream
offers multiple quality levels, automatic selection leaves bandwidth in reserve.
Native HLS fallback uses the browser's buffering policy.

### Local ABC and NBC broadcasts

A laptop needs a TV tuner and antenna to receive over-the-air TV. Check the stations
available at your home with [AntennaWeb](https://www.antennaweb.org/) before buying equipment.
A network tuner such as [HDHomeRun](https://info.hdhomerun.com/info/getting_started)
connects to an antenna by coaxial cable and to your home router by Ethernet. Scan the
channels with the tuner and verify reception in its app. Matchday does not yet have a
tuner integration. A future integration would need a home server with access to the tuner.

### Adjust playback buffering

Add or update the settings from [the commented playback example](deploy/playback.env.example)
in the file for your deployment. Missing settings use the defaults shown in the example.
Set `MATCHDAY_STARTUP_BUFFER_SECONDS=0` to start immediately as in earlier versions.
The server prefetch depth defaults to 32 segments per requested live playlist, with a
shared 256 MiB temporary disk limit. Set `MATCHDAY_SERVER_PREFETCH_SEGMENTS=0` to
disable server prefetching if a provider or network performs better without it.

| Deployment | Settings file |
| --- | --- |
| Ubuntu systemd | `/etc/matchday.env` |
| AlmaLinux Podman | `~/.config/matchday/matchday.env` |
| MacBook Air | `~/Library/Application Support/Matchday/matchday.env` |
| Local terminal | `.env` in the checkout |

Restart the service after editing, then reopen the stream. For a local terminal run, create
`.env` from the example if needed and pass it explicitly:

```sh
MATCHDAY_AUTH_ENABLED=false uv run --env-file .env uvicorn app.main:app --host 127.0.0.1 --port 8000
```

If an invalid value prevents startup, the service log names the setting to fix.

The app does not load third-party player scripts, overlays, or popup code in your browser. An
unsupported source displays an error; it never falls back to an embedded ad player. The explicitly
labeled provider-website link opens that external site only if you choose it. Ads already encoded
inside the broadcast can remain; this app does not identify or remove those video segments.

If StreamFree's API returns no live direct sources or the lookup fails, Matchday checks
the selected match page for separately listed players. Backups appear from two minutes
before kickoff. A red message below **Player source** explains the API result and
shows how many backups were found. A backup can appear on the site even if its video
playlist is unavailable to Matchday. Try **Next source** or **Reload player** after
the 30-second cache expires. **Open match on StreamFree** opens the external site
only when clicked and may show ads.

An isolated browser on the Python host observes normal media requests for sources that
require player-page discovery.
Discovery has a timeout, blocks downloads and window.open, and closes its browsing context when
finished. It does not reuse your Chrome profile or browser login. Some providers require browser
sessions, cookies, DRM, or other formats that this implementation cannot independently play.
Those sources remain unsupported. One discovery runs at a time. Switching sources waits for the
current check to finish and then checks your latest selection. Another viewing tab can still occupy
discovery; in that case, wait briefly before reloading. There is no guarantee of every source or
competition working.

Listings come from the providers and may be incomplete, duplicated, stale, or mislabeled. They
are not an authoritative fixture calendar. Arsenal is a text filter, including women's/youth
matches and other teams named Arsenal. Times use America/Los_Angeles with daylight saving time.
Competition filtering works where providers supply competition names. Listings are cached for
60 seconds and source lists for 30 seconds; video discovery runs afresh on reload.

## Video health

Readings beneath the video update every second from the actual media player. Colors and text labels
are guides: buffer under 2 seconds is red, 2–5 seconds amber, and 5+ seconds green during playback.
Chunk downloads are compared with their video duration (under half is green, half to full is amber,
full or longer is red). Live delay stays neutral. Error colors use the last 30 seconds; frame-drop
colors use recent samples (above 1% amber, above 5% red). Pause, startup, and seeking suppress
low-buffer alerts. These are playback indicators, not measurements of your ISP speed.


| Reading | Meaning |
| --- | --- |
| Buffer ahead | Seconds of downloaded video available beyond the playhead |
| Server video cache | Completed segments and MiB stored by the server for this session |
| Live window | Video available in the current playlist, including eligible cached history |
| Behind stream live edge | Estimated delay behind the provider's live playlist; not stadium-to-screen delay |
| Last video segment download | Time to download an actual video fragment through the Python relay |
| Stalls / time stalled | Playback interruptions and their duration, excluding initial startup, pause, and seeking |
| Dropped / total frames | Frames the browser could not present compared with total video frames |
| Video request errors | Media/playlist network request errors reported by hls.js, including retried errors |

A 60-second upstream live window with 6-second segments gives a starting target of about 54
seconds behind live. Cached history may widen the available window as the session continues.
If recent chunks consistently take longer to download than to watch,
try a lower-quality source such as SD, or use **Next source**. A bigger reserve can cover
brief slowdowns but eventually runs out if downloads stay slow. Dropped frames
with a healthy buffer can point to decoding/rendering trouble on the device. These observations do
not uniquely identify ISP vs provider problems, and cannot detect every frozen picture already
encoded in the upstream broadcast. Video request errors are not IP packet loss; no ICMP ping or
website response timings are presented as video health.

Video chunks are forwarded as they arrive rather than downloaded in full before being sent to the
viewer when there is no finished cached copy. Cached chunks are served from local disk, so
the chunk download time measures their delivery from Matchday. The **Server video cache**
reading distinguishes the local cache from the browser's playback reserve. hls.js uses
progressive loading for uncached delivery. Playlists are still
fully validated and rewritten before being returned. Reverse proxies must allow streaming responses;
the media endpoint sends `X-Accel-Buffering: no` for Nginx.

If the provider plays smoothly at home but Matchday buffers on a remote server, compare delivery
from that server. Run this in the checkout on the machine actually hosting Matchday:

```sh
uv run python -m app.check_streamfree --match Fleetwood --source 1
```

Use part of a currently listed match title. The check downloads three video segments and prints
first-byte time, total download time, and segment duration. Repeated downloads slower than their
video duration indicate that the server's route to the provider cannot sustain this rendition.
The provider's player can use a different CDN route or peer delivery on your home connection.
The command does not print upstream URLs or signed tokens. A larger buffer target can help
with intermittent delivery problems, and the server may keep older downloaded segments.
Sustained upstream shortages eventually exhaust the available reserve.

Native HLS playback (for browsers without Media Source support) does not expose the same fragment
and live-edge measurements; unavailable values remain blank. The locally hosted hls.js library is
pinned at 1.6.15; its license is in `app/static/vendor/HLS-LICENSE.txt`.

## Phone and Ubuntu

For a phone on the same home Wi-Fi:

```sh
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open `http://YOUR-LAPTOP-LAN-IP:8000`. Allow port 8000 on your private network if the firewall asks.
The laptop must stay awake. Enable login and set credentials before sharing this listener beyond your trusted local setup.
Use HTTPS or an encrypted private tunnel to protect your Basic Auth credentials.

On Ubuntu, copy this folder including `uv.lock` but excluding `.venv`, run `uv sync --locked --no-dev`,
install Chromium and its dependencies as above, then run uvicorn on `127.0.0.1:8000`.
For access away from home, install Tailscale on the server and phone and use
[Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve):

```sh
tailscale serve --bg http://127.0.0.1:8000
```

Open the printed HTTPS address with Tailscale connected. Do not use public Funnel or router port
forwarding for this private app. For automatic startup and background operation, follow the [Git and systemd deployment guide](deploy/README.md).

**Video now passes through the Python host.** When watching remotely, your server's download and
upload connections both matter. The fragment timing measures the complete path through that host;
it is not a direct phone-to-CDN ping. Keep a single uvicorn worker because playback sessions are in
memory. Sessions expire after four hours; Reload obtains a new one. At most eight sessions are kept.

## Learn uv

uv manages dependencies and the Python environment; FastAPI serves the page and API. There is no
React project, Node service, database, or separate frontend build step.

| Command/file | Purpose |
| --- | --- |
| `uv sync` | Creates `.venv` and installs dependencies |
| `uv run ...` | Runs a command in that environment without manual activation |
| `uv add package-name` | Adds a dependency and updates the lockfile |
| `uv add --dev package-name` | Adds a development dependency |
| `pyproject.toml` | Project metadata and dependency/tool settings |
| `uv.lock` | Exact dependency versions; keep this in Git |

## Implementation and checks

- `app/providers.py`: provider listings and source references.
- `app/media.py`: isolated video discovery, short-lived resource grants, and HLS relay.
- `app/main.py`: routes, listing cache, and application lifecycle.
- `app/static/player.js`: native video controls and actual playback measurements.
- `app/static/app.js`: match selection and source switching.

Only server-discovered source IDs can start playback. Relay URLs refer to granted resources in a
random playback session, not arbitrary user-supplied destinations. Each outbound relay request
validates public DNS addresses, pins the checked IP with the original TLS server name, and validates
redirects. HLS variant, segment, key, and initialization URLs are rewritten to session URLs. HTML
responses are rejected rather than forwarded as media. The relay preserves only the media request's
Origin, Referer, and User-Agent; it does not forward login cookies or authorization credentials.
If a media host rejects the standard HTTP client with 403, the relay retries using curl-cffi's
browser-compatible TLS/HTTP profile. The same destination validation and IP pinning apply, and
the viewing browser still receives only same-origin media. Browser-compatible connections are
reused between HLS chunks from the same validated host and IP instead of repeating a TLS handshake
for every chunk. No DRM or login-session support is added.

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

Tests cover provider parsing, partial failures, cache behavior, HLS rewriting, private-address
rejection, DNS pinning/redirect checks, unknown resource rejection, and refusal to relay HTML.
Live playback requires a separate browser check; successful listing retrieval is not evidence
that a stream works. No Arsenal broadcast or full-match reliability claim is implied by unit tests.

References: [PPV.st schedule](https://api.ppv.st/api/streams), [StreamFree API](https://streamfree.top/api),
[hls.js](https://github.com/video-dev/hls.js), [uv projects](https://docs.astral.sh/uv/guides/projects/).
