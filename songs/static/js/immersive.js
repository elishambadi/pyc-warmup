/* Immersive practice: YouTube playback + follow-along lyrics. */
(function () {
  'use strict';

  var stage = document.getElementById('stage');
  if (!stage) return;

  var videoId = stage.dataset.videoId;
  var canSync = stage.dataset.canSync === '1';
  var syncUrl = stage.dataset.syncUrl;

  var shell = document.getElementById('video-shell');
  var fallback = document.getElementById('fallback');
  var lyricsScroll = document.getElementById('lyrics-scroll');
  var liveDot = document.getElementById('live');
  var seekEl = document.getElementById('seek');
  var curEl = document.getElementById('cur');
  var durEl = document.getElementById('dur');
  var playIcon = document.getElementById('play-icon');
  var muteIcon = document.getElementById('mute-icon');
  var fsIcon = document.getElementById('fs-icon');
  var fsBtn = document.getElementById('fs-btn');

  var reduceMotion = window.matchMedia &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  var player = null;
  var ready = false;
  var failed = false;
  var started = false;
  var dragging = false;
  var duration = 0;
  var activeIndex = -1;
  var manualScrollUntil = 0;
  var lastPoll = 0;

  /* Collect timed lines once. Untimed lines stay readable but never activate. */
  var timed = [];
  Array.prototype.forEach.call(document.querySelectorAll('.line'), function (el) {
    var raw = el.getAttribute('data-time');
    if (raw === null) return;
    var time = parseFloat(raw);
    if (!Number.isFinite(time)) return;
    timed.push({ el: el, time: time });
  });
  timed.sort(function (a, b) { return a.time - b.time; });

  function formatTime(seconds) {
    if (!Number.isFinite(seconds) || seconds < 0) return '0:00';
    var total = Math.floor(seconds);
    var minutes = Math.floor(total / 60);
    var secs = total % 60;
    if (minutes >= 60) {
      var hours = Math.floor(minutes / 60);
      minutes = minutes % 60;
      return hours + ':' + (minutes < 10 ? '0' : '') + minutes + ':' + (secs < 10 ? '0' : '') + secs;
    }
    return minutes + ':' + (secs < 10 ? '0' : '') + secs;
  }

  function setAmbient(index) {
    var base = index < 0 ? 0 : index;
    stage.style.setProperty('--h1', String((262 + base * 37) % 360));
    stage.style.setProperty('--h2', String((22 + base * 53) % 360));
  }

  function findActiveIndex(time) {
    var low = 0;
    var high = timed.length - 1;
    var found = -1;
    while (low <= high) {
      var mid = (low + high) >> 1;
      if (timed[mid].time <= time + 0.06) {
        found = mid;
        low = mid + 1;
      } else {
        high = mid - 1;
      }
    }
    return found;
  }

  function scrollLineIntoView(el) {
    if (!lyricsScroll || Date.now() < manualScrollUntil) return;
    var containerBox = lyricsScroll.getBoundingClientRect();
    var lineBox = el.getBoundingClientRect();
    var target = lyricsScroll.scrollTop + (lineBox.top - containerBox.top) -
      (containerBox.height / 2) + (lineBox.height / 2);
    lyricsScroll.scrollTo({
      top: Math.max(0, target),
      behavior: reduceMotion ? 'auto' : 'smooth'
    });
  }

  function setActive(index) {
    if (index === activeIndex) return;
    activeIndex = index;

    for (var i = 0; i < timed.length; i += 1) {
      var el = timed[i].el;
      var isActive = i === index;
      el.classList.toggle('active', isActive);
      el.classList.toggle('past', index > -1 && i < index);
      if (isActive) {
        el.setAttribute('aria-current', 'true');
      } else {
        el.removeAttribute('aria-current');
      }
    }

    setAmbient(index);
    if (index > -1 && started) scrollLineIntoView(timed[index].el);
  }

  function setIcon(svg, id) {
    if (!svg) return;
    var use = svg.querySelector('use');
    if (use) use.setAttribute('href', '#' + id);
  }

  function setPlaying(isPlaying) {
    shell.classList.toggle('is-playing', isPlaying);
    shell.classList.toggle('is-paused', !isPlaying);
    setIcon(playIcon, isPlaying ? 'i-pause' : 'i-play');
    if (liveDot) liveDot.classList.toggle('is-on', isPlaying);
  }

  function togglePlay() {
    if (!ready) return;
    if (player.getPlayerState() === 1) {
      player.pauseVideo();
    } else {
      player.playVideo();
    }
  }

  function seekBy(delta) {
    if (!ready) return;
    var current = player.getCurrentTime() || 0;
    var target = current + delta;
    if (duration > 0) target = Math.min(duration, target);
    player.seekTo(Math.max(0, target), true);
    curEl.textContent = formatTime(Math.max(0, target));
  }

  function toggleMute() {
    if (!ready) return;
    if (player.isMuted()) {
      player.unMute();
      setIcon(muteIcon, 'i-volume');
    } else {
      player.mute();
      setIcon(muteIcon, 'i-mute');
    }
  }

  function toggleFullscreen() {
    var doc = document;
    if (doc.fullscreenElement || doc.webkitFullscreenElement) {
      (doc.exitFullscreen || doc.webkitExitFullscreen).call(doc);
      return;
    }
    var request = stage.requestFullscreen || stage.webkitRequestFullscreen;
    if (request) request.call(stage);
  }

  function updateFullscreenButton() {
    var active = Boolean(document.fullscreenElement || document.webkitFullscreenElement);
    setIcon(fsIcon, active ? 'i-shrink' : 'i-expand');
    if (fsBtn) {
      fsBtn.setAttribute('aria-pressed', active ? 'true' : 'false');
      fsBtn.setAttribute('aria-label', active ? 'Exit fullscreen' : 'Fullscreen');
    }
  }

  function showFallback() {
    if (!fallback) return;
    fallback.classList.add('is-visible');
    if (!fallback.querySelector('.fallback-watch')) {
      var link = document.createElement('a');
      link.className = 'fallback-watch';
      link.href = 'https://www.youtube.com/watch?v=' + encodeURIComponent(videoId);
      link.target = '_blank';
      link.rel = 'noopener';
      link.textContent = 'Watch on YouTube';
      fallback.querySelector('p').appendChild(document.createElement('br'));
      fallback.querySelector('p').appendChild(link);
    }
  }

  function handleStateChange(event) {
    var state = event.data;
    if (state === 1) {
      started = true;
      shell.classList.remove('is-buffering');
      setPlaying(true);
      if (idleTimer) {
        window.clearInterval(idleTimer);
        idleTimer = null;
      }
    } else if (state === 2) {
      shell.classList.remove('is-buffering');
      setPlaying(false);
    } else if (state === 3) {
      shell.classList.add('is-buffering');
    } else if (state === 0) {
      shell.classList.remove('is-buffering');
      setPlaying(false);
      setActive(-1);
    }
  }

  function onReady() {
    ready = true;
    duration = player.getDuration();
    if (!Number.isFinite(duration) || duration < 0) duration = 0;
    durEl.textContent = formatTime(duration);
    setPlaying(false);
    setAmbient(-1);
    if (!timed.length) startIdleAmbient();
  }

  function createPlayer() {
    if (failed || player) return;
    try {
      player = new window.YT.Player('yt-player', {
        videoId: videoId,
        host: 'https://www.youtube-nocookie.com',
        playerVars: {
          autoplay: 0,
          controls: 0,
          disablekb: 1,
          modestbranding: 1,
          rel: 0,
          playsinline: 1,
          iv_load_policy: 3,
          fs: 0,
          origin: window.location.origin
        },
        events: {
          onReady: onReady,
          onStateChange: handleStateChange,
          onError: function () {
            failed = true;
            showFallback();
          }
        }
      });
    } catch (error) {
      failed = true;
      showFallback();
    }
  }

  function loadApi() {
    if (window.YT && window.YT.Player) {
      createPlayer();
      return;
    }
    window.onYouTubeIframeAPIReady = createPlayer;
    var script = document.createElement('script');
    script.src = 'https://www.youtube.com/iframe_api';
    script.async = true;
    script.onerror = function () {
      failed = true;
      showFallback();
    };
    document.head.appendChild(script);
    window.setTimeout(function () {
      if (!ready && !failed) {
        failed = true;
        showFallback();
      }
    }, 12000);
  }

  /* Idle ambience when the trainer has not timed anything yet. */
  var idleTimer = null;
  function startIdleAmbient() {
    if (reduceMotion) return;
    var step = 0;
    idleTimer = window.setInterval(function () {
      step = (step + 1) % 12;
      stage.style.setProperty('--h1', String((262 + step * 29) % 360));
      stage.style.setProperty('--h2', String((22 + step * 31) % 360));
    }, 14000);
  }

  /* ---------------- controls ---------------- */

  var playBtn = document.getElementById('play-btn');
  if (playBtn) playBtn.addEventListener('click', togglePlay);

  var centerBtn = document.getElementById('center-play');
  if (centerBtn) centerBtn.addEventListener('click', togglePlay);

  var catcher = document.getElementById('click-catcher');
  if (catcher) catcher.addEventListener('click', togglePlay);

  var backBtn = document.getElementById('back-btn');
  if (backBtn) backBtn.addEventListener('click', function () { seekBy(-10); });

  var fwdBtn = document.getElementById('fwd-btn');
  if (fwdBtn) fwdBtn.addEventListener('click', function () { seekBy(10); });

  var muteBtn = document.getElementById('mute-btn');
  if (muteBtn) muteBtn.addEventListener('click', toggleMute);

  if (fsBtn) fsBtn.addEventListener('click', toggleFullscreen);
  document.addEventListener('fullscreenchange', updateFullscreenButton);
  document.addEventListener('webkitfullscreenchange', updateFullscreenButton);

  if (seekEl) {
    seekEl.addEventListener('input', function () {
      dragging = true;
      var ratio = Number(seekEl.value) / 1000;
      seekEl.style.setProperty('--progress', (ratio * 100) + '%');
      if (duration > 0) curEl.textContent = formatTime(ratio * duration);
    });
    seekEl.addEventListener('change', function () {
      var ratio = Number(seekEl.value) / 1000;
      if (ready && duration > 0) player.seekTo(ratio * duration, true);
      dragging = false;
    });
  }

  /* Click a lyric to jump to it. */
  document.querySelectorAll('.line').forEach(function (el) {
    el.addEventListener('click', function () {
      var raw = el.getAttribute('data-time');
      if (raw === null || !ready) return;
      var time = parseFloat(raw);
      if (!Number.isFinite(time)) return;
      player.seekTo(time, true);
      if (player.getPlayerState() !== 1) player.playVideo();
      started = true;
    });
  });

  /* Let manual scrolling win for a few seconds. */
  if (lyricsScroll) {
    ['wheel', 'touchstart', 'pointerdown'].forEach(function (name) {
      lyricsScroll.addEventListener(name, function () {
        manualScrollUntil = Date.now() + 5000;
      }, { passive: true });
    });
  }

  document.addEventListener('keydown', function (event) {
    if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
    var tag = (event.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || event.target.isContentEditable) return;

    var interactive = event.target.closest && event.target.closest('button, a');
    if (interactive && (event.key === ' ' || event.key === 'Enter')) return;

    switch (event.key) {
      case ' ':
      case 'k':
      case 'K':
        event.preventDefault();
        togglePlay();
        break;
      case 'ArrowLeft':
        event.preventDefault();
        seekBy(-5);
        break;
      case 'ArrowRight':
        event.preventDefault();
        seekBy(5);
        break;
      case 'f':
      case 'F':
        event.preventDefault();
        toggleFullscreen();
        break;
      case 'm':
      case 'M':
        event.preventDefault();
        toggleMute();
        break;
      case 's':
      case 'S':
        if (canSync && syncUrl) {
          event.preventDefault();
          window.location.href = syncUrl;
        }
        break;
      case 'Home':
        event.preventDefault();
        if (ready) {
          player.seekTo(0, true);
          curEl.textContent = '0:00';
        }
        break;
      case 'Escape':
        if (document.fullscreenElement) document.exitFullscreen();
        break;
      default:
        break;
    }
  });

  /* ---------------- time loop ---------------- */

  function tick(now) {
    if (ready && !dragging && now - lastPoll > 120) {
      lastPoll = now;
      var current = player.getCurrentTime();
      if (Number.isFinite(current)) {
        var mediaDuration = player.getDuration();
        if (Number.isFinite(mediaDuration) && mediaDuration > 0 &&
            Math.abs(mediaDuration - duration) > 0.5) {
          duration = mediaDuration;
          durEl.textContent = formatTime(duration);
        }

        curEl.textContent = formatTime(current);

        if (duration > 0) {
          var ratio = Math.min(1, Math.max(0, current / duration));
          seekEl.value = String(Math.round(ratio * 1000));
          seekEl.style.setProperty('--progress', (ratio * 100) + '%');
        }

        if (timed.length) setActive(findActiveIndex(current));
      }
    }
    window.requestAnimationFrame(tick);
  }

  loadApi();
  window.requestAnimationFrame(tick);

  /* Pause the idle ambience once real playback starts driving it. */
  if (idleTimer) {
    document.addEventListener('visibilitychange', function () {
      if (document.hidden && idleTimer) window.clearInterval(idleTimer);
    });
  }
})();
