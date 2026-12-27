const $ = (id) => document.getElementById(id);
const names = {ak47live: 'Ak47Live', streamfree: 'StreamFree', ppv: 'PPV.st', daddylive: 'DaddyLive', golazo: 'CBS Sports'};
const providerOrder = ['ak47live', 'streamfree', 'ppv', 'daddylive'];
const sportFilters = {arsenal: 'football', football: 'football', nba: 'basketball', nfl: 'nfl'};
const golazo = {
  id: 'golazo', provider: 'golazo', sport: 'football', title: 'CBS Sports Golazo Network',
  page_url: 'https://www.cbssports.com/watch/cbs-sports-golazo-network',
};
let matches = [], providers = [], sportView = 'arsenal', selected = null, sources = [], sourceIndex = 0;
let selectionRequest = 0, listingRequest = 0;
let playbackRequest = 0;
let activeSession = null;
let reserveTimer = null;
let resolvingVideo = null;
const directPlayer = new DirectPlayer();
const dateFormat = new Intl.DateTimeFormat('en-US', {timeZone: 'America/Los_Angeles', month: 'short', day: 'numeric'});
const timeFormat = new Intl.DateTimeFormat('en-US', {timeZone: 'America/Los_Angeles', hour: 'numeric', minute: '2-digit', timeZoneName: 'short'});

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

async function getJSON(url) {
  const response = await fetch(url, {signal: AbortSignal.timeout(45000)});
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `Request failed (${response.status})`);
  }
  return response.json();
}

function isSeahawks(match) {
  return match.sport === 'nfl' && /\b(?:seahawks|seattle)\b/i.test(match.title);
}

function isArsenal(match) {
  return /\barsenal\b/i.test(match.title);
}

function prioritizeMatches(items) {
  return [...items].sort((a, b) => Number(isSeahawks(b)) - Number(isSeahawks(a)) ||
    providerOrder.indexOf(a.provider) - providerOrder.indexOf(b.provider));
}

function renderMatches() {
  updateMatchSwitcher();
  const search = $('search').value.trim().toLowerCase();
  const provider = $('provider').value;
  const filtered = matches.filter(m =>
    m.sport === sportFilters[sportView] &&
    (sportView !== 'arsenal' || isArsenal(m)) &&
    (sportView !== 'football' || m.major_competition) &&
    (!provider || m.provider === provider) && `${m.title} ${m.league}`.toLowerCase().includes(search));
  $('matches').replaceChildren();
  $('result-count').textContent = `${filtered.length} listing${filtered.length === 1 ? '' : 's'} · availability varies by source`;
  if (!filtered.length) {
    const unavailable = providers.find(status => status.id === provider && status.error);
    if (unavailable) {
      $('matches').append(element('div', 'empty', `${unavailable.name} · ${unavailable.error}`));
      return;
    }
    const gameType = {nba: 'NBA games', nfl: 'NFL games', football: 'major European football matches'};
    const box = element('div', 'empty', sportView === 'arsenal'
      ? 'No Arsenal matches in the current provider listings. These feeds are not a complete season schedule.'
      : `No ${gameType[sportView]} found. Try another filter or check the provider status below.`);
    if (sportView === 'arsenal') {
      box.append(element('br'));
      const button = element('button', '', 'Browse all football');
      button.addEventListener('click', () => setSport('football'));
      box.append(button);
    }
    $('matches').append(box);
    return;
  }
  const ordered = prioritizeMatches(filtered);
  renderMatchGroup('Seattle Seahawks', ordered.filter(isSeahawks), true);
  for (const provider of providerOrder) {
    renderMatchGroup(names[provider], ordered.filter(match => match.provider === provider && !isSeahawks(match)));
  }
}

function renderMatchGroup(title, group, featured = false) {
  if (!group.length) return;
  const section = element('section', `provider-section${featured ? ' featured-section' : ''}`);
  const heading = element('h3', 'provider-heading', title);
  const grid = element('div', 'matches');
  for (const match of group) {
    const row = element('article', `match${featured ? ' featured' : ''}${selected?.id === match.id ? ' selected' : ''}`);
    const kickoff = element('div', 'kickoff');
    if (match.starts_at) {
      const date = new Date(match.starts_at * 1000);
      kickoff.append(element('strong', '', dateFormat.format(date)), document.createTextNode(timeFormat.format(date)));
    } else kickoff.textContent = match.live_listing ? 'Live listing · kickoff unavailable' : 'Time unavailable';
    const details = element('div');
    details.append(element('h4', 'match-title', match.title), element('span', 'competition', match.league));
    const watch = match.external_watch
      ? element('a', 'external-watch', `Watch on ${names[match.provider]} ↗`)
      : element('button', '', selected?.id === match.id ? 'Selected' : 'Watch →');
    watch.setAttribute('aria-label', `Watch ${match.title} on ${names[match.provider]}`);
    if (match.external_watch) {
      watch.href = match.page_url;
      watch.target = '_blank';
      watch.rel = 'noopener noreferrer';
      watch.setAttribute('aria-label', `Watch ${match.title} on ${names[match.provider]} (opens in a new tab)`);
    } else {
      watch.addEventListener('click', () => selectMatch(match));
    }
    const thumbnail = element('div', `match-art art-${match.sport}`);
    thumbnail.setAttribute('aria-hidden', 'true');
    thumbnail.append(element('span', 'art-league', match.league || 'FOOTBALL'), element('span', 'art-play', '▶'), element('span', 'art-provider', names[match.provider]));
    row.append(thumbnail, kickoff, details, element('span', 'provider-name', names[match.provider]), watch);
    grid.append(row);
  }
  section.append(heading, grid);
  $('matches').append(section);
}

function updateMatchSwitcher() {
  const menu = $('switch-match');
  const options = prioritizeMatches(matches.filter(match => !match.external_watch &&
    match.id !== selected?.id && match.sport === selected?.sport &&
    (match.sport !== 'football' || match.major_competition || (sportView === 'arsenal' && isArsenal(match)))));
  if (selected?.sport === 'football' && selected.id !== golazo.id) options.push(golazo);
  const prompt = element('option', '', 'Switch match');
  prompt.value = '';
  menu.replaceChildren(prompt);
  for (const match of options) {
    const option = element('option', '', match === golazo ? match.title : `${names[match.provider]} · ${match.title}`);
    option.value = match.id;
    menu.append(option);
  }
  menu.disabled = !options.length;
}

function theaterMode(enabled) {
  $('watch-room').classList.toggle('theater', enabled);
  $('theater').setAttribute('aria-pressed', String(enabled));
}

function setSport(view) {
  sportView = view;
  $('golazo-channel').hidden = sportFilters[view] !== 'football';
  for (const tab of Object.keys(sportFilters)) {
    $(tab).setAttribute('aria-pressed', String(view === tab));
  }
  renderMatches();
}

async function loadMatches() {
  const request = ++listingRequest;
  $('refresh').disabled = true;
  $('matches').setAttribute('aria-busy', 'true');
  try {
    const data = await getJSON('/api/matches');
    if (request !== listingRequest) return;
    matches = data.matches;
    providers = data.providers;
    renderMatches();
    $('provider-status').replaceChildren();
    for (const provider of providers) {
      const link = element('a', `provider-chip${provider.error ? ' error' : ''}`,
        `${provider.name}: ${provider.error || `${provider.count} listings`}`);
      link.href = provider.url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      $('provider-status').append(link);
    }
    $('updated').textContent = `Fetched ${timeFormat.format(new Date(data.fetched_at))}. Listings cached for 60 seconds; source results for 30 seconds. Kickoff times and titles are supplied by the providers.`;
  } catch (error) {
    if (request !== listingRequest) return;
    $('result-count').textContent = `Could not refresh: ${error.message}`;
    if (!matches.length) $('matches').replaceChildren(element('div', 'empty', 'The app could not load listings. Use Refresh listings to try again.'));
  } finally {
    if (request === listingRequest) {
      $('refresh').disabled = false;
      $('matches').setAttribute('aria-busy', 'false');
    }
  }
}

function sourceStatus(message = '') {
  $('source-status').textContent = message;
  $('source-status').hidden = !message;
}

function releaseSession(session) {
  if (session) fetch(`/api/media/${encodeURIComponent(session)}`, {
    method: 'DELETE', headers: {'X-Matchday-Request': '1'}, keepalive: true,
  }).catch(() => {});
}

function monitorReserve(session) {
  if (!session) return;
  const update = async () => {
    try {
      const data = await getJSON(`/api/reserve/${encodeURIComponent(session)}`);
      if (activeSession !== session) return;
      $('server-reserve').textContent = data.enabled
        ? `${data.segments} segments · ${(data.bytes / 1048576).toFixed(1)} MB`
        : 'Disabled';
    } catch {
      if (activeSession === session) $('server-reserve').textContent = 'Unavailable';
    }
  };
  update();
  reserveTimer = setInterval(update, 4000);
}

function clearPlayer(message) {
  playbackRequest++;
  clearInterval(reserveTimer);
  reserveTimer = null;
  releaseSession(activeSession);
  activeSession = null;
  $('server-reserve').textContent = '—';
  $('player-status').setAttribute('data-tone', 'neutral');
  directPlayer.stop();
  const placeholder = element('div', 'placeholder');
  placeholder.append(element('h2', '', message));
  $('screen').replaceChildren(placeholder);
  $('stop-player').disabled = true;
}

async function selectMatch(match) {
  const request = ++selectionRequest;
  const previousSource = selected?.id === match.id ? sources[sourceIndex]?.url : null;
  $('watch-room').hidden = false;
  selected = match;
  sources = [];
  sourceIndex = 0;
  sourceStatus();
  clearPlayer('Finding available sources…');
  $('watch-title').textContent = match.title;
  $('watch-provider').textContent = `Provider · ${names[match.provider]}`;
  $('watch-source').hidden = true;
  $('watch-source').textContent = '';
  $('player-status').textContent = `Checking ${names[match.provider]}…`;
  $('original').href = match.page_url;
  $('original').textContent = match.provider === 'streamfree'
    ? 'Open match on StreamFree (may show ads) ↗'
    : 'Visit provider website (may show ads) ↗';
  if (match.provider === 'ak47live') $('original').textContent = 'Open Ak47Live public playlist ↗';
  $('original').hidden = false;
  $('source-select').replaceChildren(element('option', '', 'Checking sources…'));
  $('source-select').disabled = true;
  $('reload-player').disabled = true;
  $('next-source').disabled = true;
  renderMatches();
  $('stage').scrollIntoView({behavior: 'smooth', block: 'start'});
  try {
    const data = await getJSON(`/api/matches/${encodeURIComponent(match.id)}/streams`);
    if (request !== selectionRequest) return;
    sources = data.streams;
    const backups = sources.filter(source => source.backup).length;
    const warning = data.warnings.join(' · ');
    const backupInfo = backups ? `Match page lists ${backups} backup${backups === 1 ? '' : 's'}.` : '';
    sourceStatus([warning, backupInfo].filter(Boolean).join(' ') ||
      (!sources.length ? `${names[match.provider]} returned no sources.` : ''));
    sourceIndex = Math.max(0, sources.findIndex(source => source.url === previousSource));
    $('source-select').replaceChildren();
    sources.forEach((source, i) => {
      const option = element('option', '', source.label);
      option.value = String(i);
      $('source-select').append(option);
    });
    $('reload-player').disabled = false;
    if (!sources.length) {
      clearPlayer('No source available yet.');
      $('source-select').append(element('option', '', 'No sources available'));
      $('player-status').textContent = 'Retry shortly or open the provider page.';
      return;
    }
    $('source-select').disabled = false;
    $('next-source').disabled = sources.length < 2;
    playSource();
  } catch (error) {
    if (request !== selectionRequest) return;
    clearPlayer('Sources could not be loaded.');
    $('source-select').replaceChildren(element('option', '', 'Sources unavailable'));
    sourceStatus(`Source lookup failed. ${error.message}`);
    $('player-status').textContent = 'Reload the player to check again.';
    $('reload-player').disabled = false;
  }
}

async function playSource() {
  const source = sources[sourceIndex];
  if (!source) return;
  clearPlayer('Finding the direct video…');
  const request = playbackRequest;
  $('source-select').value = String(sourceIndex);
  $('stop-player').disabled = false;
  $('watch-source').textContent = `Selected source · ${source.label}`;
  $('watch-source').hidden = false;
  if (selected.provider === 'daddylive') {
    $('original').href = source.url;
    $('original').textContent = 'Open channel on DaddyLive (may show ads) ↗';
  }
  const previous = resolvingVideo;
  let release;
  const current = new Promise(resolve => { release = resolve; });
  resolvingVideo = current;
  let countdown = null;
  $('player-status').textContent = previous
    ? 'Waiting for the previous source check to finish…'
    : 'Resolving video without loading the provider’s player…';
  try {
    // Let an in-flight server discovery finish, then resolve only the latest selection.
    // Switching sources rapidly must not send competing discovery requests.
    if (previous) await previous;
    if (request !== playbackRequest) return;
    const deadline = performance.now() + 20000;
    const updateCountdown = () => {
      if (request !== playbackRequest) return;
      const seconds = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
      const action = source.daddylive ? 'Checking DaddyLive players'
        : source.backup ? 'Checking backup for direct video' : 'Finding direct video';
      $('player-status').textContent = `${action} · ${seconds} second${seconds === 1 ? '' : 's'} left…`;
    };
    updateCountdown();
    countdown = setInterval(updateCountdown, 250);
    const response = await fetch(`/api/matches/${encodeURIComponent(selected.id)}/play/${encodeURIComponent(source.id)}`, {
      method: 'POST', headers: {'X-Matchday-Request': '1'}, signal: AbortSignal.timeout(20000),
    });
    const data = await response.json();
    if (request !== playbackRequest) {
      if (response.ok) releaseSession(data.session);
      return;
    }
    if (!response.ok) throw new Error(data.detail || 'Direct playback unavailable');
    directPlayer.start(data.url, data.playback_settings);
    activeSession = data.session || null;
    monitorReserve(activeSession);
  } catch (error) {
    if (request !== playbackRequest) return;
    const message = error.name === 'TimeoutError'
      ? 'Video did not become available within 20 seconds. Try another source.'
      : error.message || 'Direct playback unavailable for this source.';
    clearPlayer(message);
    $('player-status').setAttribute('data-tone', 'bad');
    $('player-status').textContent = message;
  } finally {
    clearInterval(countdown);
    release();
    if (resolvingVideo === current) resolvingVideo = null;
  }
}

$('arsenal').addEventListener('click', () => setSport('arsenal'));
$('football').addEventListener('click', () => setSport('football'));
$('nba').addEventListener('click', () => setSport('nba'));
$('nfl').addEventListener('click', () => setSport('nfl'));
$('search').addEventListener('input', renderMatches);
$('provider').addEventListener('change', renderMatches);
$('watch-golazo').addEventListener('click', () => selectMatch(golazo));
$('refresh').addEventListener('click', loadMatches);
$('switch-match').addEventListener('change', event => {
  const match = event.target.value === golazo.id ? golazo
    : matches.find(item => item.id === event.target.value && !item.external_watch);
  if (match) selectMatch(match);
});
try { theaterMode(localStorage.getItem('matchday.theater') === 'true'); } catch { /* Storage may be disabled. */ }
$('theater').addEventListener('click', () => {
  const enabled = !$('watch-room').classList.contains('theater');
  theaterMode(enabled);
  try { localStorage.setItem('matchday.theater', String(enabled)); } catch { /* Session only. */ }
  $('stage').scrollIntoView({block: 'start'});
});
$('source-select').addEventListener('change', () => {sourceIndex = Number($('source-select').value); playSource();});
$('next-source').addEventListener('click', () => {sourceIndex = (sourceIndex + 1) % sources.length; playSource();});
$('reload-player').addEventListener('click', () => {if (selected) selectMatch(selected);});
$('stop-player').addEventListener('click', () => {clearPlayer('Playback stopped.'); $('player-status').textContent = 'Select a source or reload to start again.';});
if (typeof window !== 'undefined') {
  window.addEventListener('pagehide', event => {
    if (!event.persisted) releaseSession(activeSession);
  });
}
loadMatches();
