/* Trainer studio: stamp lyric lines against a YouTube video. */
(function () {
  'use strict';

  var root = document.getElementById('sync');
  if (!root) return;

  var videoId = root.dataset.videoId;
  var saveUrl = root.dataset.saveUrl;
  var songTitle = root.dataset.songTitle || document.title;
  var total = parseInt(root.dataset.total, 10) || 0;

  var rowsEl = document.getElementById('rows');
  var rows = Array.prototype.slice.call(document.querySelectorAll('.row'));
  var rowByLineId = {};
  rows.forEach(function (row) { rowByLineId[row.dataset.lineId] = row; });

  var shell = document.querySelector('.video-shell');
  var fallback = document.getElementById('fallback');
  var clockEl = document.getElementById('clock');
  var curEl = document.getElementById('cur');
  var durEl = document.getElementById('dur');
  var seekEl = document.getElementById('seek');
  var statEl = document.getElementById('stat');
  var statusEl = document.getElementById('status');
  var targetEl = document.getElementById('target');
  var targetNum = document.getElementById('target-num');
  var targetText = document.getElementById('target-text');
  var playIcon = document.getElementById('play-icon');
  var muteIcon = document.getElementById('mute-icon');
  var toastEl = document.getElementById('toast');
  var poster = document.getElementById('poster');

  var player = null;
  var ready = false;
  var failed = false;
  var playing = false;
  var dragging = false;
  var duration = 0;
  var cursor = -1;
  var nowRow = null;
  var lastPoll = 0;
  var toastTimer = null;
  var pendingPlay = false;

  function track(action, name, value) {
    if (window.pycTrack) window.pycTrack('Sync studio', action, name, value);
  }

  /* ---------------- small helpers ---------------- */

  function csrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
  }

  function getTime(row) {
    var raw = row.getAttribute('data-time');
    if (raw === null) return null;
    var value = parseFloat(raw);
    return Number.isFinite(value) ? value : null;
  }

  function formatTime(seconds, tenths) {
    if (!Number.isFinite(seconds) || seconds < 0) seconds = 0;
    var total = Math.floor(seconds);
    var minutes = Math.floor(total / 60);
    var secs = total % 60;
    var base = minutes + ':' + (secs < 10 ? '0' : '') + secs;
    if (!tenths) return base;
    return base + '.' + Math.floor((seconds - total) * 10);
  }

  function setStatus(state, label) {
    statusEl.className = 'status' + (state ? ' is-' + state : '');
    statusEl.textContent = label;
  }

  function toast(message, isError) {
    if (!toastEl) return;
    toastEl.textContent = message;
    toastEl.classList.toggle('is-error', Boolean(isError));
    toastEl.classList.add('is-visible');
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () {
      toastEl.classList.remove('is-visible');
    }, 2600);
  }

  function updateStats() {
    var timed = rows.filter(function (row) { return getTime(row) !== null; }).length;
    statEl.textContent = timed + '/' + total + ' timed';
  }

  function refreshOrder() {
    var previous = null;
    rows.forEach(function (row) {
      var time = getTime(row);
      var out = false;
      if (time !== null) {
        if (previous !== null && time < previous - 0.05) out = true;
        previous = time;
      }
      row.classList.toggle('is-out-of-order', out);
    });
  }

  function setTime(row, seconds) {
    row.setAttribute('data-time', seconds.toFixed(3));
    row.classList.add('has-time');
    row.querySelector('[data-time-label]').textContent = formatTime(seconds, false);
    updateStats();
    refreshOrder();
  }

  function clearTime(row) {
    row.removeAttribute('data-time');
    row.classList.remove('has-time', 'is-out-of-order');
    row.querySelector('[data-time-label]').textContent = '--:--';
    updateStats();
    refreshOrder();
  }

  function updateTarget() {
    if (cursor < 0 || !rows[cursor]) {
      targetEl.classList.add('is-empty');
      targetNum.textContent = '—';
      targetText.textContent = 'Select a lyric line to begin.';
      return;
    }
    var row = rows[cursor];
    var time = getTime(row);
    targetEl.classList.remove('is-empty');
    targetNum.textContent = String(cursor + 1).padStart(2, '0');
    var text = row.querySelector('.row-text').textContent.trim();
    if (text.length > 90) text = text.slice(0, 89) + '…';
    if (time !== null) {
      targetText.textContent = text + ' — already at ' + formatTime(time, true) + 's; stamping replaces it.';
    } else {
      targetText.textContent = text;
    }
  }

  function scrollRowIntoView(row) {
    if (!rowsEl || !row) return;
    var box = rowsEl.getBoundingClientRect();
    var rowBox = row.getBoundingClientRect();
    if (rowBox.top < box.top + 8 || rowBox.bottom > box.bottom - 8) {
      rowsEl.scrollTop += (rowBox.top - box.top) - (box.height / 2) + (rowBox.height / 2);
    }
  }

  function select(index, shouldScroll) {
    if (!rows.length) { cursor = -1; updateTarget(); return; }
    index = Math.max(0, Math.min(rows.length - 1, index));
    if (rows[cursor]) rows[cursor].classList.remove('is-selected');
    cursor = index;
    rows[cursor].classList.add('is-selected');
    updateTarget();
    if (shouldScroll !== false) scrollRowIntoView(rows[cursor]);
  }

  /* ---------------- API ---------------- */

  function request(method, body) {
    return window.fetch(saveUrl, {
      method: method,
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': csrfToken(),
        'X-Requested-With': 'XMLHttpRequest',
        'Accept': 'application/json'
      },
      body: JSON.stringify(body || {})
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (payload) {
        if (!response.ok) throw new Error(payload.error || 'That did not save.');
        return payload;
      });
    });
  }

  function saveTiming(row, seconds, previous) {
    setStatus('saving', 'Saving…');
    request('POST', { line_id: Number(row.dataset.lineId), timestamp: seconds })
      .then(function (payload) {
        setTime(row, payload.timestamp);
        setStatus('saved', 'Saved');
        updateTarget();
      })
      .catch(function (error) {
        if (previous === null) { clearTime(row); } else { setTime(row, previous); }
        updateTarget();
        setStatus('error', 'Not saved');
        toast(error.message, true);
      });
  }

  function stampSelected() {
    if (cursor < 0) return;
    if (!ready) {
      toast('Start the video first.', true);
      return;
    }
    var row = rows[cursor];
    var time = player.getCurrentTime();
    if (!Number.isFinite(time) || time < 0) {
      toast('The player is not reporting a time yet.', true);
      return;
    }
    var previous = getTime(row);
    setTime(row, time);
    updateTarget();
    saveTiming(row, time, previous);
    track('Stamp', songTitle, cursor + 1);
    select(cursor + 1);
  }

  /* ---------------- player ---------------- */

  function setIcon(svg, id) {
    if (!svg) return;
    var use = svg.querySelector('use');
    if (use) use.setAttribute('href', '#' + id);
  }

  function setPlaying(value) {
    playing = value;
    setIcon(playIcon, value ? 'i-pause' : 'i-play');
    if (!value && nowRow) {
      nowRow.classList.remove('is-now');
      nowRow = null;
    }
  }

  function togglePlay() {
    if (!ready) {
      pendingPlay = true;
      return;
    }
    if (player.getPlayerState() === 1) player.pauseVideo(); else player.playVideo();
  }

  function seekBy(delta) {
    if (!ready) return;
    var target = (player.getCurrentTime() || 0) + delta;
    if (duration > 0) target = Math.min(duration, target);
    player.seekTo(Math.max(0, target), true);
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

  function playFromRow(row) {
    var time = getTime(row);
    if (time === null) {
      toast('Give this line a timestamp first.', true);
      return;
    }
    select(rows.indexOf(row));
    player.seekTo(time, true);
    player.playVideo();
  }

  function showFallback() {
    if (fallback) fallback.classList.add('is-visible');
  }

  function onReady() {
    ready = true;
    duration = player.getDuration();
    if (!Number.isFinite(duration) || duration < 0) duration = 0;
    durEl.textContent = formatTime(duration, true);
    setPlaying(false);
    if (pendingPlay) {
      pendingPlay = false;
      player.playVideo();
    }
  }

  function onStateChange(event) {
    if (event.data === 1) {
      setPlaying(true);
      if (poster) poster.classList.remove('is-visible');
    } else if (event.data === 2 || event.data === 0) {
      setPlaying(false);
    }
  }

  function createPlayer() {
    if (failed || player) return;
    try {
      player = new window.YT.Player('yt-player', {
        videoId: videoId,
        host: 'https://www.youtube-nocookie.com',
        playerVars: {
          autoplay: 0, controls: 0, disablekb: 1, modestbranding: 1,
          rel: 0, playsinline: 1, iv_load_policy: 3, fs: 0,
          origin: window.location.origin
        },
        events: {
          onReady: onReady,
          onStateChange: onStateChange,
          onError: function () { failed = true; showFallback(); }
        }
      });
    } catch (error) {
      failed = true;
      showFallback();
    }
  }

  function loadApi() {
    if (window.YT && window.YT.Player) { createPlayer(); return; }
    window.onYouTubeIframeAPIReady = createPlayer;
    var script = document.createElement('script');
    script.src = 'https://www.youtube.com/iframe_api';
    script.async = true;
    script.onerror = function () { failed = true; showFallback(); };
    document.head.appendChild(script);
    window.setTimeout(function () {
      if (!ready && !failed) { failed = true; showFallback(); }
    }, 12000);
  }

  function updateNow(time) {
    var candidate = null;
    for (var i = 0; i < rows.length; i += 1) {
      var t = getTime(rows[i]);
      if (t !== null && t <= time + 0.06) candidate = rows[i];
    }
    if (candidate === nowRow) return;
    if (nowRow) nowRow.classList.remove('is-now');
    nowRow = candidate;
    if (nowRow && playing) nowRow.classList.add('is-now');
  }

  function tick(now) {
    if (ready && !dragging && now - lastPoll > 100) {
      lastPoll = now;
      var current = player.getCurrentTime();
      if (Number.isFinite(current)) {
        var mediaDuration = player.getDuration();
        if (Number.isFinite(mediaDuration) && mediaDuration > 0 &&
            Math.abs(mediaDuration - duration) > 0.5) {
          duration = mediaDuration;
          durEl.textContent = formatTime(duration, true);
        }
        clockEl.textContent = formatTime(current, true);
        curEl.textContent = formatTime(current, true);
        if (duration > 0) {
          var ratio = Math.min(1, Math.max(0, current / duration));
          seekEl.value = String(Math.round(ratio * 1000));
          seekEl.style.setProperty('--progress', (ratio * 100) + '%');
        }
        updateNow(current);
      }
    }
    window.requestAnimationFrame(tick);
  }

  /* ---------------- wiring ---------------- */

  document.getElementById('play-btn').addEventListener('click', togglePlay);
  if (poster) poster.addEventListener('click', togglePlay);
  document.getElementById('click-catcher').addEventListener('click', togglePlay);
  document.getElementById('back-btn').addEventListener('click', function () { seekBy(-5); });
  document.getElementById('fwd-btn').addEventListener('click', function () { seekBy(5); });
  document.getElementById('mute-btn').addEventListener('click', toggleMute);
  document.getElementById('stamp-btn').addEventListener('click', stampSelected);

  seekEl.addEventListener('input', function () {
    dragging = true;
    var ratio = Number(seekEl.value) / 1000;
    seekEl.style.setProperty('--progress', (ratio * 100) + '%');
    if (duration > 0) {
      clockEl.textContent = formatTime(ratio * duration, true);
      curEl.textContent = formatTime(ratio * duration, true);
    }
  });
  seekEl.addEventListener('change', function () {
    var ratio = Number(seekEl.value) / 1000;
    if (ready && duration > 0) player.seekTo(ratio * duration, true);
    dragging = false;
  });

  rowsEl.addEventListener('click', function (event) {
    var row = event.target.closest('.row');
    if (!row) return;
    var action = event.target.closest('[data-action]');
    var kind = action ? action.dataset.action : 'select';
    var index = rows.indexOf(row);

    if (kind === 'select') {
      select(index, false);
    } else if (kind === 'play') {
      playFromRow(row);
    } else if (kind === 'stamp') {
      select(index, false);
      stampSelected();
    } else if (kind === 'clear') {
      var previous = getTime(row);
      if (previous === null) return;
      clearTime(row);
      track('Clear line', songTitle, index + 1);
      select(index, false);
      setStatus('saving', 'Saving…');
      request('DELETE', { line_id: Number(row.dataset.lineId) })
        .then(function () { setStatus('saved', 'Saved'); updateTarget(); })
        .catch(function (error) {
          if (error.message && error.message.indexOf('No timing') !== -1) {
            setStatus('saved', 'Saved');
            return;
          }
          setTime(row, previous);
          setStatus('error', 'Not saved');
          toast(error.message, true);
        });
    }
  });

  document.querySelectorAll('[data-shift]').forEach(function (button) {
    button.addEventListener('click', function () {
      var shift = parseFloat(button.dataset.shift);
      if (!Number.isFinite(shift) || !rows.length) return;
      track('Shift', shift);
      setStatus('saving', 'Saving…');
      request('POST', { shift: shift })
        .then(function (payload) {
          (payload.timestamps || []).forEach(function (item) {
            var row = rowByLineId[String(item.line_id)];
            if (row) setTime(row, item.timestamp);
          });
          setStatus('saved', 'Saved');
          updateTarget();
          toast('Shifted every timing by ' + (shift > 0 ? '+' : '') + shift + 's');
        })
        .catch(function (error) {
          setStatus('error', 'Not saved');
          toast(error.message, true);
        });
    });
  });

  var clearAll = document.getElementById('clear-all');
  var clearArmed = false;
  var clearTimer = null;
  clearAll.addEventListener('click', function () {
    if (!clearArmed) {
      clearArmed = true;
      clearAll.textContent = 'Really clear?';
      clearTimer = window.setTimeout(function () {
        clearArmed = false;
        clearAll.textContent = 'Clear all';
      }, 3200);
      return;
    }
    window.clearTimeout(clearTimer);
    clearArmed = false;
    clearAll.textContent = 'Clear all';
    track('Clear all', songTitle);
    setStatus('saving', 'Saving…');
    request('POST', { clear: true })
      .then(function () {
        rows.forEach(function (row) { clearTime(row); });
        setStatus('saved', 'Saved');
        updateTarget();
        toast('All timings cleared');
      })
      .catch(function (error) {
        setStatus('error', 'Not saved');
        toast(error.message, true);
      });
  });

  document.addEventListener('keydown', function (event) {
    if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
    var tag = (event.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || event.target.isContentEditable) return;

    if (event.key === 'Enter') {
      if (event.target.closest && event.target.closest('button, a')) return;
      event.preventDefault();
      if (cursor > -1) playFromRow(rows[cursor]);
      return;
    }

    switch (event.key) {
      case ' ':
        event.preventDefault();
        stampSelected();
        break;
      case 'ArrowUp':
        event.preventDefault();
        select(cursor - 1);
        break;
      case 'ArrowDown':
        event.preventDefault();
        select(cursor + 1);
        break;
      case 'ArrowLeft':
        event.preventDefault();
        seekBy(-2);
        break;
      case 'ArrowRight':
        event.preventDefault();
        seekBy(2);
        break;
      case 'Backspace':
      case 'Delete':
        if (cursor > -1) {
          event.preventDefault();
          rows[cursor].querySelector('[data-action="clear"]').click();
        }
        break;
      case 'k':
      case 'K':
        event.preventDefault();
        togglePlay();
        break;
      default:
        break;
    }
  });

  /* ---------------- boot ---------------- */

  updateStats();
  refreshOrder();

  var firstUntimed = rows.findIndex(function (row) { return getTime(row) === null; });
  select(firstUntimed > -1 ? firstUntimed : 0, false);

  track('Open', songTitle);

  loadApi();
  window.requestAnimationFrame(tick);
})();
