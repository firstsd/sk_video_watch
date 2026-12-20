/* Native video + locally hosted hls.js. No provider HTML, frames, or scripts. */
class DirectPlayer {
  constructor() {
    this.video = null;
    this.hls = null;
    this.timer = null;
  }

  text(id, value) { document.getElementById(id).textContent = value; }

  health(id, value, tone = 'neutral', label = '') {
    const node = document.getElementById(id);
    node.textContent = value;
    node.dataset.tone = tone;
    node.dataset.label = label;
  }

  stop() {
    clearInterval(this.timer);
    this.timer = null;
    if (this.hls) this.hls.destroy();
    this.hls = null;
    if (this.video) {
      this.video.pause();
      this.video.removeAttribute('src');
      this.video.load();
      this.video.remove();
    }
    this.video = null;
    for (const id of ['video-buffer', 'video-delay', 'video-segment', 'video-stalls', 'video-dropped', 'video-errors']) this.health(id, '—');
    this.health('video-state', 'Stopped');
    this.text('video-window', '—');
    this.text('health-summary', 'Waiting for playback measurements.');
  }

  start(url, settings) {
    this.stop();
    const video = document.createElement('video');
    this.video = video;
    video.controls = true;
    video.playsInline = true;
    video.preload = 'auto';
    video.setAttribute('aria-label', 'Match video');
    document.getElementById('screen').replaceChildren(video);
    this.text('video-state', 'Loading');
    this.text('player-status', 'Loading direct video. Press play if your browser pauses autoplay.');
    let started = false, stalls = 0, stalledAt = null, stalledMs = 0, stallMediaTime = 0;
    let lastTime = 0, lastProgress = performance.now(), errors = 0;
    let networkRecovery = 0, mediaRecovery = 0, failed = false;
    let lastChunk = null, errorTimes = [], frameSamples = [], downloads = [];
    // Let hls.js append normally. Only defer the initial play() call, never
    // pause a running stream or resume a viewer's deliberate pause.
    let preparing = false, firstPlayable = null, reserve = 0;
    const attemptPlay = () => {
      preparing = false;
      video.play().catch(() => {
        if (this.video === video) this.text('player-status', 'Video ready. Press play to start.');
      });
    };
    const finishStall = () => {
      if (stalledAt !== null) stalledMs += performance.now() - stalledAt;
      stalledAt = null;
    };
    const markStall = () => {
      if (started && !failed && !video.paused && !video.seeking && stalledAt === null) {
        stalls++;
        stalledAt = performance.now();
        stallMediaTime = video.currentTime;
      }
    };
    const fail = (message) => {
      preparing = false;
      failed = true;
      finishStall();
      video.pause();
      this.text('video-state', 'Error');
      this.text('player-status', message);
    };
    const update = () => {
      if (this.video !== video) return;
      let ahead = 0;
      for (let i = 0; i < video.buffered.length; i++) {
        if (video.currentTime >= video.buffered.start(i) && video.currentTime <= video.buffered.end(i)) {
          ahead = video.buffered.end(i) - video.currentTime;
          break;
        }
      }
      if (preparing && video.readyState >= 3) {
        firstPlayable ??= performance.now();
        // Audio and video boundaries may differ by a fraction of a second.
        if (ahead + 0.15 >= reserve || performance.now() - firstPlayable >= 15000) {
          attemptPlay();
        } else {
          this.text('player-status', `Preparing video · ${ahead.toFixed(1)} of ${reserve.toFixed(0)} s ready. Press play to start now.`);
        }
      }
      if (video.currentTime > lastTime + 0.01) {
        if (video.readyState >= 2 && !video.paused) started = true;
        lastProgress = performance.now();
        if (stalledAt !== null && video.readyState >= 3 && video.currentTime > stallMediaTime + 0.05) finishStall();
      } else if (!document.hidden && performance.now() - lastProgress > 2000) markStall();
      lastTime = video.currentTime;
      const active = started && !video.paused && !video.seeking && !video.ended && !failed;
      const bufferTone = !active ? 'neutral' : ahead < 2 ? 'bad' : ahead < 5 ? 'warn' : 'good';
      this.health('video-buffer', started || video.readyState ? `${ahead.toFixed(1)} s` : '—', bufferTone,
        !active ? 'Video ready to play' : ahead < 2 ? 'Low · buffering risk' : ahead < 5 ? 'Watch · little reserve' : 'Good · healthy reserve');
      const details = this.hls?.latestLevelDetails;
      const latency = this.hls?.latency;
      this.health('video-delay', details?.live && started && Number.isFinite(latency) ? `${Math.max(0, latency).toFixed(1)} s` : '—', 'neutral', 'Behind the provider, not the stadium');
      const duration = stalledMs + (stalledAt === null ? 0 : performance.now() - stalledAt);
      this.health('video-stalls', `${stalls} / ${(duration / 1000).toFixed(1)} s`, !started ? 'neutral' : stalledAt !== null ? 'bad' : 'good', stalledAt !== null ? 'Buffering now' : `${stalls ? 'Recovered · ' : ''}Count / total time`);
      const quality = video.getVideoPlaybackQuality?.();
      const now = performance.now();
      if (quality && active) {
        frameSamples.push({at: now, dropped: quality.droppedVideoFrames, total: quality.totalVideoFrames});
        frameSamples = frameSamples.filter(sample => now - sample.at <= 10000);
      } else frameSamples = [];
      const first = frameSamples[0];
      const frames = first ? quality.totalVideoFrames - first.total : 0;
      const dropRate = frames > 0 ? Math.max(0, quality.droppedVideoFrames - first.dropped) / frames : null;
      this.health('video-dropped', quality && started ? `${quality.droppedVideoFrames} / ${quality.totalVideoFrames}` : '—', dropRate === null ? 'neutral' : dropRate > .05 ? 'bad' : dropRate > .01 ? 'warn' : 'good', dropRate === null ? 'Dropped / total · measuring' : `${(dropRate * 100).toFixed(1)}% dropped recently`);
      errorTimes = errorTimes.filter(at => now - at < 30000);
      this.health('video-errors', String(errors), !started ? 'neutral' : errorTimes.length >= 3 ? 'bad' : errorTimes.length ? 'warn' : 'good', `${errorTimes.length} in the last 30 seconds`);
      if (lastChunk) {
        const ratio = lastChunk.ms / (lastChunk.seconds * 1000);
        const recent = active && Number.isFinite(ratio) && lastChunk.seconds > 0 && now - lastChunk.at < Math.max(15000, lastChunk.seconds * 3000);
        this.health('video-segment', `${Math.round(lastChunk.ms)} ms`, !recent ? 'neutral' : ratio >= 1 ? 'bad' : ratio >= .5 ? 'warn' : 'good', !recent ? 'Last sample · not current' : ratio >= 1 ? 'Slow · cannot keep up' : ratio >= .5 ? 'Watch · download slowing' : 'Good · faster than playback');
      }
      const state = failed ? 'Error' : video.ended ? 'Ended' : preparing ? 'Preparing' : video.seeking ? 'Seeking' : video.paused ? 'Paused' : stalledAt !== null ? 'Buffering' : started ? 'Playing' : 'Loading';
      this.health('video-state', state, failed || stalledAt !== null ? 'bad' : active ? bufferTone : 'neutral');
      downloads = downloads.filter(chunk => now - chunk.at < 60000);
      const slow = downloads.length >= 3 && downloads.reduce((sum, chunk) =>
        sum + chunk.ms - 1000 * chunk.seconds, 0) >= 0;
      let summary = 'Healthy buffer. Video is ready to keep playback moving.';
      if (failed) summary = 'Playback failed. Reload or try another source.';
      else if (preparing) summary = 'Building a reserve before playback. Press play to skip the wait.';
      else if (!active) summary = `${state}. Health colors resume when video is playing.`;
      else if (slow) summary = 'Recent downloads are too slow to build a reserve. Try an SD source or Next source.';
      else if (stalledAt !== null) summary = 'Buffering now. The player is waiting for more video.';
      else if (ahead < 2) summary = 'Buffer running low. Playback may pause if video delivery does not catch up.';
      else if (ahead < 5) summary = 'Small buffer. Keep an eye on video delivery.';
      else if (errorTimes.length) summary = 'Video has a healthy buffer, but recent requests needed attention.';
      this.text('health-summary', summary);
    };
    video.addEventListener('waiting', markStall);
    video.addEventListener('play', () => { preparing = false; });
    video.addEventListener('canplay', () => { if (preparing) update(); });
    video.addEventListener('playing', () => {
      preparing = false;
      failed = false;
      finishStall();
      lastProgress = performance.now();
      this.text('player-status', 'Playing direct video. Video health updates every second.');
      update();
    });
    video.addEventListener('pause', () => { finishStall(); update(); });
    video.addEventListener('seeking', () => { finishStall(); });
    video.addEventListener('seeked', () => { lastProgress = performance.now(); lastTime = video.currentTime; });
    video.addEventListener('error', () => {
      // hls.js handles MediaSource errors and may recover by reattaching the video.
      if (!this.hls) fail('The video could not be decoded or loaded. Try another source.');
    });
    if (window.Hls?.isSupported()) {
      const {
        live_target_seconds: preferredDelay,
        live_max_seconds: maxDelay,
        forward_buffer_seconds: forwardBuffer,
        startup_buffer_seconds: startupBuffer = 0,
        back_buffer_seconds: backBuffer,
      } = settings;
      const hls = new Hls({
        enableWorker: true,
        progressive: true,
        lowLatencyMode: false,
        startLevel: -1,
        capLevelToPlayerSize: true,
        // Keep headroom for fluctuating delivery when multiple variants exist.
        abrBandWidthFactor: 0.8,
        abrBandWidthUpFactor: 0.6,
        // Give the relay its 15 s read timeout before abandoning a slow segment.
        fragLoadPolicy: {default: {...Hls.DefaultConfig.fragLoadPolicy.default, maxTimeToFirstByteMs: 15000}},
        maxBufferLength: forwardBuffer,
        maxMaxBufferLength: forwardBuffer,
        backBufferLength: backBuffer,
        liveSyncDuration: preferredDelay,
        liveMaxLatencyDuration: maxDelay,
        liveSyncOnStallIncrease: 0,
      });
      this.hls = hls;
      preparing = startupBuffer > 0;
      hls.on(Hls.Events.LEVEL_UPDATED, (_, {details}) => {
        const {live, totalduration, targetduration} = details;
        this.text('video-window', live && totalduration > 0 ? `${totalduration.toFixed(0)} s` : '—');
        reserve = 0;
        if (!live || !Number.isFinite(totalduration) || totalduration <= 0 ||
            !Number.isFinite(targetduration) || targetduration <= 0) return;
        // Leave one segment of margin at the start of a short playlist window.
        const target = Math.min(preferredDelay, Math.max(targetduration, totalduration - targetduration));
        // A short feed can add another segment on its first refresh. Keep
        // already downloaded video while waiting for that refresh.
        reserve = Math.min(startupBuffer, forwardBuffer, preferredDelay, totalduration);
        if (hls.config.liveSyncDuration !== target) hls.targetLatency = target;
      });
      // Recovery also attaches media; reloading here would discard its resume position.
      hls.once(Hls.Events.MEDIA_ATTACHED, () => hls.loadSource(url));
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        if (!startupBuffer) attemptPlay();
      });
      hls.on(Hls.Events.FRAG_LOADED, (_, data) => {
        if (data.frag.type !== 'main' || data.frag.sn === 'initSegment') return;
        const stats = data.part?.stats || data.frag.stats;
        const duration = stats.loading.end - stats.loading.start;
        if (Number.isFinite(duration) && duration > 0) {
          lastChunk = {ms: duration, seconds: data.part?.duration || data.frag.duration, at: performance.now()};
          if (lastChunk.seconds > 0) downloads = [...downloads.slice(-4), lastChunk];
        }
      });
      hls.on(Hls.Events.ERROR, (_, data) => {
        if (data.type === Hls.ErrorTypes.NETWORK_ERROR) { errors++; errorTimes.push(performance.now()); }
        if (!data.fatal) return;
        const code = Number(data.response?.code);
        const detail = `${data.details || data.type}${code > 0 ? `, HTTP ${code}` : ''}`;
        if (data.type === Hls.ErrorTypes.NETWORK_ERROR && networkRecovery++ < 2) {
          this.text('player-status', `Video request failed (${detail}). Retrying…`);
          hls.startLoad(video.currentTime || -1);
        } else if (data.type === Hls.ErrorTypes.MEDIA_ERROR && mediaRecovery++ < 1) {
          this.text('player-status', `Recovering video playback (${detail})…`);
          hls.recoverMediaError();
        } else {
          hls.stopLoad();
          fail(`Video delivery failed (${detail}). Reload for a fresh stream or try another source.`);
        }
        update();
      });
      hls.attachMedia(video);
    } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
      video.autoplay = true;
      video.src = url;
      video.addEventListener('loadedmetadata', attemptPlay, {once: true});
      this.text('video-segment', 'Not exposed');
    } else {
      fail('This browser does not support HLS video. Please use a current Chrome or Safari.');
    }
    // Only playback events and media requests feed these numbers; no website probes.
    this.timer = setInterval(update, 1000);
    update();
  }
}
