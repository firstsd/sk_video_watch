const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const playbackSettings = {
  live_target_seconds: 100,
  live_max_seconds: 130,
  forward_buffer_seconds: 110,
  back_buffer_seconds: 20,
};

class Video extends EventTarget {
  constructor() {
    super();
    this.currentTime = 42;
    this.readyState = 4;
    this.paused = false;
    this.buffered = {length: 0};
  }
  setAttribute() {}
  removeAttribute() {}
  load() {}
  remove() {}
  pause() { this.paused = true; }
  play() { this.paused = false; return Promise.resolve(); }
}

class Hls {
  static DefaultConfig = {fragLoadPolicy: {default: {maxLoadTimeMs: 120000}}};
  static Events = {MEDIA_ATTACHED: 'attached', MANIFEST_PARSED: 'manifest', LEVEL_UPDATED: 'level', FRAG_LOADED: 'fragment', ERROR: 'error'};
  static ErrorTypes = {NETWORK_ERROR: 'networkError', MEDIA_ERROR: 'mediaError'};
  static isSupported() { return true; }
  constructor(options) { this.options = options; this.config = {...options}; this.events = {}; this.loads = []; this.starts = []; }
  set targetLatency(seconds) { this.config.liveSyncDuration = seconds; }
  on(event, fn) { (this.events[event] ||= []).push(fn); }
  once(event, fn) {
    this.on(event, (...args) => {
      this.events[event] = this.events[event].filter(item => item !== once);
      fn(...args);
    });
    const once = this.events[event].at(-1);
  }
  emit(event, data) { for (const fn of [...(this.events[event] || [])]) fn(event, data); }
  attachMedia(video) { this.video = video; this.emit(Hls.Events.MEDIA_ATTACHED); }
  loadSource(url) { this.loads.push(url); }
  startLoad(position) { this.starts.push(position); }
  recoverMediaError() { this.attachMedia(this.video); }
  stopLoad() {}
  destroy() {}
}

function setup(initial = {}) {
  const nodes = new Map();
  const document = {
    createElement: () => Object.assign(new Video(), initial),
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, {textContent: '', dataset: {}, replaceChildren() {}});
      return nodes.get(id);
    },
  };
  let now = 0, update;
  const context = vm.createContext({
    document, window: {Hls}, Hls, performance: {now: () => now},
    setInterval(fn) { update = fn; return 1; }, clearInterval() { update = null; },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../app/static/player.js'), 'utf8') + '\nthis.Player = DirectPlayer;', context);
  return {player: new context.Player(), nodes, tick(ms = 0) { now += ms; update?.(); }};
}

function prepareLive(windowSeconds = 60, target = 18) {
  const state = setup({readyState: 0, paused: true, currentTime: 0});
  const {player} = state;
  player.start('/media/playlist', {...playbackSettings, startup_buffer_seconds: target});
  const {video, hls} = player;
  video.currentTime = 42;
  video.readyState = 4;
  video.buffered = {length: 1, start: () => 42, end: () => 48};
  hls.emit(Hls.Events.MANIFEST_PARSED);
  hls.emit(Hls.Events.LEVEL_UPDATED, {
    details: {live: true, totalduration: windowSeconds, targetduration: 6},
  });
  video.dispatchEvent(new Event('canplay'));
  return {...state, video, hls};
}

test('live startup waits for contiguous playable video and respects manual pause', () => {
  const {player, video, nodes, tick} = prepareLive();
  assert.equal(video.paused, true);
  assert.match(nodes.get('player-status').textContent, /6.0 of 18 s/);
  assert.equal(nodes.get('video-window').textContent, '60 s');
  video.buffered = {length: 2, start: i => [42, 56][i], end: i => [48, 78][i]};
  tick(2000);
  assert.equal(video.paused, true);
  video.buffered = {length: 1, start: () => 42, end: () => 59.98};
  tick(1000);
  assert.equal(video.paused, false);
  video.pause();
  tick(20000);
  assert.equal(video.paused, true);
  player.stop();
  assert.equal(nodes.get('video-window').textContent, '—');
});

test('a short live window can build a reserve over a playlist refresh', () => {
  const {video, tick, nodes} = prepareLive(12);
  assert.equal(video.paused, true);
  assert.match(nodes.get('player-status').textContent, /6.0 of 12 s/);
  video.buffered.end = () => 54;
  tick(6000);
  assert.equal(video.paused, false);
});

test('zero reserve and a viewer pressing play avoid extra waiting', () => {
  assert.equal(prepareLive(60, 0).video.paused, false);
  const {video, tick} = prepareLive();
  video.play();
  video.dispatchEvent(new Event('play'));
  video.pause();
  tick(16000);
  assert.equal(video.paused, true);
});

test('a slow stream starts after 15 seconds of preparing and reports sustained slow delivery', () => {
  const {video, hls, nodes, tick} = prepareLive();
  tick(14999);
  assert.equal(video.paused, true);
  tick(1);
  assert.equal(video.paused, false);
  assert.equal(hls.options.fragLoadPolicy.default.maxTimeToFirstByteMs, 15000);
  assert.equal(hls.options.fragLoadPolicy.default.maxLoadTimeMs, 120000);
  for (let sn = 1; sn <= 3; sn++) {
    hls.emit(Hls.Events.FRAG_LOADED, {
      frag: {type: 'main', sn, duration: 6, stats: {loading: {start: 0, end: 6900}}},
    });
  }
  video.currentTime += 1;
  tick(1000);
  assert.match(nodes.get('health-summary').textContent, /SD source/);
  video.currentTime += 1;
  tick(60000);
  assert.doesNotMatch(nodes.get('health-summary').textContent, /SD source/);
});

test('media recovery preserves the existing source and does not prematurely pause the video', () => {
  const {player, nodes} = setup();
  player.start('/media/playlist', playbackSettings);
  const hls = player.hls;
  hls.firstLevel = 1;
  hls.emit(Hls.Events.MANIFEST_PARSED);
  assert.equal(hls.loadLevel, undefined);
  assert.equal(hls.options.progressive, true);
  assert.equal(hls.options.lowLatencyMode, false);
  assert.equal(hls.options.startLevel, -1);
  assert.equal(hls.options.capLevelToPlayerSize, true);
  player.video.dispatchEvent(new Event('error'));
  assert.equal(player.video.paused, false);
  hls.emit(Hls.Events.ERROR, {type: Hls.ErrorTypes.MEDIA_ERROR, details: 'bufferAppendError', fatal: true});
  assert.deepEqual(hls.loads, ['/media/playlist']);
  player.video.dispatchEvent(new Event('playing'));
  assert.notEqual(nodes.get('video-state').textContent, 'Error');
  hls.emit(Hls.Events.ERROR, {type: Hls.ErrorTypes.NETWORK_ERROR, details: 'fragLoadError', fatal: true});
  assert.deepEqual(hls.starts, [42]);
  player.stop();
});

test('live delay fits the available window and returns to the preferred target on a longer feed', () => {
  const {player} = setup();
  player.start('/media/playlist', playbackSettings);
  const hls = player.hls;
  assert.equal(hls.config.liveSyncDuration, 100);
  assert.equal(hls.config.liveMaxLatencyDuration, 130);
  assert.equal(hls.config.maxBufferLength, 110);
  assert.equal(hls.config.maxMaxBufferLength, 110);
  assert.equal(hls.config.backBufferLength, 20);
  const update = (duration, live = true) => hls.emit(Hls.Events.LEVEL_UPDATED, {
    details: {live, totalduration: duration, targetduration: 6},
  });
  update(60);
  assert.equal(hls.config.liveSyncDuration, 54);
  update(240);
  assert.equal(hls.config.liveSyncDuration, 100);
  update(30, false);
  update(NaN);
  assert.equal(hls.config.liveSyncDuration, 100);
  player.stop();
});

test('rapid source switching waits for the active check and skips superseded selections', async () => {
  const requests = [], starts = [], nodes = new Map();
  const node = () => ({append() {}, replaceChildren() {}, addEventListener() {}, setAttribute() {}});
  const document = {
    createElement: node,
    getElementById(id) { if (!nodes.has(id)) nodes.set(id, node()); return nodes.get(id); },
  };
  const context = vm.createContext({
    document, AbortSignal, performance, setInterval, clearInterval,
    DirectPlayer: class { stop() {} start(url, settings) { starts.push([url, settings]); } },
    fetch(url, options) { return new Promise(resolve => requests.push({url, resolve, options})); },
  });
  const source = fs.readFileSync(path.join(__dirname, '../app/static/app.js'), 'utf8');
  vm.runInContext(source.replace(/\nloadMatches\(\);\s*$/, '\n'), context);
  vm.runInContext("selected={id:'match'}; sources=[{id:'a',label:'A'},{id:'b',label:'B'},{id:'c',label:'C'}]", context);
  const a = vm.runInContext('playSource()', context);
  const b = vm.runInContext('sourceIndex=1; playSource()', context);
  const c = vm.runInContext('sourceIndex=2; playSource()', context);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].options.headers['X-Matchday-Request'], '1');
  assert.match(nodes.get('player-status').textContent, /previous source check/);
  requests[0].resolve({ok: true, json: async () => ({url: '/video/a'})});
  await new Promise(setImmediate);
  assert.deepEqual(requests.map(r => r.url), ['/api/matches/match/play/a', '/api/matches/match/play/c']);
  assert.deepEqual(starts, []);
  requests[1].resolve({ok: true, json: async () => ({url: '/video/c', playback_settings: playbackSettings})});
  await Promise.all([a, b, c]);
  assert.deepEqual(starts, [['/video/c', playbackSettings]]);
});

test('buffer health shows risk only during playback and returns to neutral when paused', () => {
  const {player, nodes} = setup();
  player.start('/media/playlist', playbackSettings);
  const video = player.video;
  video.buffered = {length: 1, start: () => 40, end: () => 43};
  video.dispatchEvent(new Event('playing'));
  assert.equal(nodes.get('video-buffer').dataset.tone, 'bad');
  assert.match(nodes.get('video-buffer').dataset.label, /buffering risk/);
  video.buffered.end = () => 50;
  video.dispatchEvent(new Event('playing'));
  assert.equal(nodes.get('video-buffer').dataset.tone, 'good');
  video.pause();
  video.dispatchEvent(new Event('pause'));
  assert.equal(nodes.get('video-buffer').dataset.tone, 'neutral');
  player.stop();
  assert.equal(nodes.get('video-buffer').textContent, '—');
  assert.equal(nodes.get('video-buffer').dataset.tone, 'neutral');
});

test('source countdown uses elapsed time and clears its timer on timeout', async () => {
  const nodes = new Map(), timers = new Map();
  let now = 0, rejectRequest;
  const node = () => ({append() {}, replaceChildren() {}, addEventListener() {}, setAttribute() {}});
  const context = vm.createContext({
    document: {createElement: node, getElementById(id) { if (!nodes.has(id)) nodes.set(id, node()); return nodes.get(id); }},
    AbortSignal, performance: {now: () => now},
    setInterval(fn) { timers.set(1, fn); return 1; },
    clearInterval(id) { timers.delete(id); },
    DirectPlayer: class { stop() {} start() {} },
    fetch() { return new Promise((resolve, reject) => { rejectRequest = reject; }); },
  });
  const source = fs.readFileSync(path.join(__dirname, '../app/static/app.js'), 'utf8');
  vm.runInContext(source.replace(/\nloadMatches\(\);\s*$/, '\n'), context);
  vm.runInContext("selected={id:'match'}; sources=[{id:'a',label:'A'}]", context);
  const pending = vm.runInContext('playSource()', context);
  assert.match(nodes.get('player-status').textContent, /20 seconds left/);
  now = 5100;
  timers.get(1)();
  assert.match(nodes.get('player-status').textContent, /15 seconds left/);
  now = 20000;
  timers.get(1)();
  assert.match(nodes.get('player-status').textContent, /0 seconds left/);
  rejectRequest({name: 'TimeoutError'});
  await pending;
  assert.match(nodes.get('player-status').textContent, /within 20 seconds/);
  assert.equal(timers.size, 0);
});

test('theater mode keeps the player and switching only offers in-app games in the same sport', () => {
  const nodes = new Map(), storage = new Map();
  const node = () => ({
    children: [], attributes: {}, handlers: {}, classes: new Set(),
    get classList() {
      return {
        toggle: (name, on) => on ? this.classes.add(name) : this.classes.delete(name),
        contains: name => this.classes.has(name),
      };
    },
    addEventListener(event, fn) { this.handlers[event] = fn; },
    setAttribute(name, value) { this.attributes[name] = value; },
    replaceChildren(...items) { this.children = items; },
    append(item) { this.children.push(item); },
    scrollIntoView() {},
  });
  const document = {
    createElement: node,
    getElementById(id) { if (!nodes.has(id)) nodes.set(id, node()); return nodes.get(id); },
  };
  const context = vm.createContext({
    document,
    localStorage: {getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value)},
    DirectPlayer: class { stop() { assert.fail('Changing size must keep the current video'); } },
  });
  const source = fs.readFileSync(path.join(__dirname, '../app/static/app.js'), 'utf8');
  vm.runInContext(source.replace(/\nloadMatches\(\);\s*$/, '\n'), context);
  const button = nodes.get('theater');
  button.handlers.click();
  assert.equal(button.attributes['aria-pressed'], 'true');
  assert.equal(storage.get('matchday.theater'), 'true');
  assert.ok(nodes.get('watch-room').classes.has('theater'));
  button.handlers.click();
  assert.equal(button.attributes['aria-pressed'], 'false');
  vm.runInContext(`
    matches = [
      {id:'current', sport:'football', provider:'streamfree', major_competition:true},
      {id:'another', sport:'football', provider:'ak47live', major_competition:true},
      {id:'elsewhere', sport:'football', provider:'ppv', major_competition:true, external_watch:true},
      {id:'nba', sport:'basketball', provider:'streamfree'},
      {id:'nfl-current', sport:'nfl', provider:'ak47live', title:'Packers vs Bears'},
      {id:'nfl-backup', sport:'nfl', provider:'daddylive', title:'Rams vs Seattle'},
      {id:'nfl-primary', sport:'nfl', provider:'ak47live', title:'Rams vs Seahawks'},
      {id:'nfl-other', sport:'nfl', provider:'streamfree', title:'Bills vs Broncos'},
      {id:'nfl-external', sport:'nfl', provider:'ppv', title:'Rams vs Seahawks', external_watch:true},
      {id:'minor-league', sport:'football', provider:'ak47live', title:'Team A vs Team B', major_competition:false},
      {id:'arsenal-youth', sport:'football', provider:'streamfree', title:'Arsenal U21 vs Chelsea U21', major_competition:false},
    ];
    sportView = 'football';
    selected = matches[0];
    updateMatchSwitcher();
  `, context);
  const options = () => nodes.get('switch-match').children.map(option => option.value);
  assert.deepEqual(options(), ['', 'another', 'golazo']);
  vm.runInContext('selected = golazo; updateMatchSwitcher();', context);
  assert.deepEqual(options(), ['', 'another', 'current']);
  vm.runInContext('selected = matches[3]; updateMatchSwitcher();', context);
  assert.deepEqual(options(), ['']);
  vm.runInContext('selected = matches[4]; updateMatchSwitcher();', context);
  assert.deepEqual(options(), ['', 'nfl-primary', 'nfl-backup', 'nfl-other']);
});
