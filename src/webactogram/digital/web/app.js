/* WebActogram digital actogram - production local client for the R1a personal instrument. */
(function () {
  'use strict';

  var TOKEN = '';
  (function () {
    var match = (window.location.hash || '').match(/(?:^#|&)token=([A-Za-z0-9_-]+)/);
    if (match) {
      TOKEN = match[1];
      try { window.history.replaceState(null, '', window.location.pathname + window.location.search); } catch (err) { /* fragment already detached from API requests */ }
    }
  })();
  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  var DOW = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  var DOW_LONG = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  var OFFSET_MIN = -new Date().getTimezoneOffset();
  var CONSENT_LABEL = { off: 'not opted in', enabled: 'enabled', paused: 'paused' };
  var STATUS_LABEL = {
    not_collected: 'not collected yet', ok: 'last read ok', access_denied: 'access denied',
    locked: 'database locked', unavailable: 'source unavailable', corrupt: 'source corrupt',
    unsupported_schema: 'unsupported history schema', source_error: 'read error'
  };

  var els = {};
  ['topbar-status', 'onboarding-banner', 'atlas-subtitle', 'atlas-summary', 'range-presets', 'range-start',
    'range-end', 'bin-controls', 'plot-mode', 'source-filter', 'legend', 'plot-caption', 'plot-extra',
    'grid-scroll', 'inner', 'ruler', 'rows', 'inspector', 'link-panel', 'tape-panel', 'setup-dialog',
    'invite-dialog', 'export-dialog', 'toast-region'].forEach(function (id) {
    els[id] = document.getElementById(id);
  });

  var state = {
    api: null,
    view: null,
    offset: OFFSET_MIN,
    binMin: 30,
    doublePlot: false,
    rangeStart: null,
    rangeEnd: null,
    rangeTouched: false,
    visible: new Set(),
    selected: null,
    binDetails: null,
    liveTape: null,
    livePolling: false,
    liveTimer: null,
    syncTimer: null,
    syncing: false,
    invite: null,
    setup: { choice: null, selected: new Set() }
  };

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function api(path, options) {
    options = options || {};
    var headers = Object.assign({ 'X-WebActogram-Token': TOKEN }, options.headers || {});
    if (options.body && !headers['Content-Type']) headers['Content-Type'] = 'application/json';
    return fetch(path, { method: options.method || 'GET', headers: headers, body: options.body }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) throw new Error(data && data.error ? data.error : ('request failed (' + res.status + ')'));
        return data;
      });
    });
  }

  function toast(message) {
    var region = els['toast-region'];
    region.innerHTML = '';
    var node = document.createElement('div');
    node.className = 'toast';
    node.setAttribute('role', 'status');
    var text = document.createElement('span');
    text.textContent = message;
    var close = document.createElement('button');
    close.type = 'button';
    close.className = 'toast-close';
    close.setAttribute('aria-label', 'Dismiss message');
    close.textContent = '\u00d7';
    close.addEventListener('click', function () { if (node.parentNode) node.parentNode.removeChild(node); });
    node.appendChild(text);
    node.appendChild(close);
    region.appendChild(node);
    setTimeout(function () { if (node.parentNode) node.parentNode.removeChild(node); }, 5200);
  }

  function sourceById(id) {
    var list = state.api ? state.api.sources : [];
    for (var i = 0; i < list.length; i++) if (list[i].source_id === id) return list[i];
    return null;
  }
  function sourceRole(id) {
    var list = state.api ? state.api.sources : [];
    for (var i = 0; i < list.length; i++) if (list[i].source_id === id) return i % 6;
    return 0;
  }
  function visibleSources() {
    var list = state.api ? state.api.sources : [];
    return list.filter(function (s) { return state.visible.has(s.source_id); });
  }

  function dateFromUtcUs(utcUs, offsetMin) {
    var ms = Math.floor((utcUs + offsetMin * 60000000) / 1000);
    return new Date(ms).toISOString().slice(0, 10);
  }
  function addDays(dateStr, days) {
    var d = new Date(dateStr + 'T00:00:00Z');
    d.setUTCDate(d.getUTCDate() + days);
    return d.toISOString().slice(0, 10);
  }
  function minDate(a, b) { return a < b ? a : b; }
  function maxDate(a, b) { return a > b ? a : b; }
  function todayLocalDate() {
    var serverUs = state.api ? state.api.server_time_utc_us : Date.now() * 1000;
    return dateFromUtcUs(serverUs, state.offset);
  }
  function latestLocalDate() {
    var h = state.api && state.api.history;
    if (h && h.last_observation_utc_us != null) return dateFromUtcUs(h.last_observation_utc_us, state.offset);
    return todayLocalDate();
  }
  function earliestLocalDate() {
    var h = state.api && state.api.history;
    if (h && h.first_observation_utc_us != null) return dateFromUtcUs(h.first_observation_utc_us, state.offset);
    return null;
  }
  function applyDefaultRange() {
    var end = latestLocalDate();
    var start = addDays(end, -27);
    var earliest = earliestLocalDate();
    if (earliest && earliest < start) start = minDate(start, addDays(end, -27));
    if (earliest && earliest > start) start = earliest;
    if (start > end) start = end;
    state.rangeStart = start;
    state.rangeEnd = end;
  }
  function offsetLabelFromMinutes(offset) {
    var sign = offset >= 0 ? '+' : '-';
    var abs = Math.abs(offset);
    var hh = String(Math.floor(abs / 60)).padStart(2, '0');
    var mm = String(abs % 60).padStart(2, '0');
    return 'UTC' + sign + hh + ':' + mm;
  }
  function clockLabel(minutes) {
    var m = ((minutes % 1440) + 1440) % 1440;
    return String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');
  }
  function dateInfo(dateStr) {
    var d = new Date(dateStr + 'T00:00:00Z');
    return {
      dow: DOW[d.getUTCDay()], dd: String(d.getUTCDate()).padStart(2, '0'),
      mon: MONTHS[d.getUTCMonth()], long: DOW_LONG[d.getUTCDay()] + ' ' + d.getUTCDate() + ' ' + MONTHS[d.getUTCMonth()] + ' ' + d.getUTCFullYear()
    };
  }

  function loadState() {
    return api('/api/state').then(function (data) {
      state.api = data;
      var ids = data.sources.map(function (s) { return s.source_id; });
      if (!state.knownSourceIds) state.knownSourceIds = new Set();
      ids.forEach(function (id) {
        if (!state.knownSourceIds.has(id)) { state.knownSourceIds.add(id); state.visible.add(id); }
      });
      if (!state.rangeStart || !state.rangeTouched) applyDefaultRange();
    });
  }

  function loadView() {
    var params = new URLSearchParams({
      start: state.rangeStart, end: state.rangeEnd, bin: String(state.binMin), offset: String(state.offset)
    });
    return api('/api/view?' + params.toString()).then(function (data) {
      state.view = data;
      return api('/api/live/tape?limit=60').catch(function () { return null; });
    }).then(function (tape) {
      state.liveTape = tape;
      renderAll();
      updateLiveTimer();
      updateSyncTimer();
    });
  }

  function updateLiveTimer() {
    var liveReady = state.api && state.api.sources.some(function (s) {
      return s.is_live && s.consent === 'enabled' && s.live_config;
    });
    if (liveReady && !state.liveTimer) {
      state.liveTimer = setInterval(tickLive, 1000);
    } else if (!liveReady && state.liveTimer) {
      clearInterval(state.liveTimer);
      state.liveTimer = null;
    }
  }

  function updateSyncTimer() {
    var hasPairs = state.api && state.api.pairs && state.api.pairs.length > 0;
    if (hasPairs && !state.syncTimer) {
      state.syncTimer = setInterval(syncAllSilent, 15000);
    } else if (!hasPairs && state.syncTimer) {
      clearInterval(state.syncTimer);
      state.syncTimer = null;
    }
  }

  function syncAllSilent() {
    if (state.syncing || !state.api || !state.api.pairs || !state.api.pairs.length) return;
    state.syncing = true;
    api('/api/sync/now', { method: 'POST', body: '{}' }).then(function (result) {
      var imported = (result.results || []).reduce(function (n, r) { return n + (r.imported || 0); }, 0);
      var statusChanged = (result.results || []).some(function (r) { return r.status !== 'ok'; });
      if (imported > 0) return loadState().then(loadView);
      if (statusChanged) return loadState().then(function () { renderAll(); updateSyncTimer(); });
    }).catch(function () {}).then(function () { state.syncing = false; });
  }

  function tickLive() {
    if (state.livePolling) return;
    if (!state.api || !state.api.sources.some(function (s) { return s.is_live && s.consent === 'enabled' && s.live_config; })) return;
    state.livePolling = true;
    api('/api/live/tick', { method: 'POST', body: '{}' }).then(function (result) {
      var changed = (result.results || []).some(function (r) { return r.status === 'appended' || r.status === 'extended'; });
      if (changed) return loadState().then(loadView);
    }).catch(function () {
      /* A transient tick failure leaves a gap; the next tick is measured independently and no quiet sample is invented. */
    }).then(function () { state.livePolling = false; });
  }

  function reloadAll() {
    return loadState().then(loadView);
  }

  function renderAll() {
    if (!state.api || !state.view) return;
    renderTopbar();
    renderBanner();
    renderAtlas();
    renderToolbar();
    renderLegend();
    renderGrid();
    renderInspector();
    renderLinkPanel();
    renderTapePanel();
  }

  function renderTopbar() {
    var h = state.api.history;
    var enabled = state.api.sources.filter(function (s) { return s.consent === 'enabled'; }).length;
    var pills = [
      '<span class="status-pill"><span class="dot"></span>Local offline store</span>',
      '<span class="status-pill"><span class="dot"></span>' + esc(h.observation_count) + ' timestamps retained</span>',
      '<span class="status-pill ' + (enabled ? '' : 'off') + '"><span class="dot"></span>' + enabled + ' source' + (enabled === 1 ? '' : 's') + ' enabled</span>',
      '<span class="status-pill off"><span class="dot"></span>Display clock ' + esc(offsetLabelFromMinutes(state.offset)) + '</span>'
    ];
    if (state.api.pairs && state.api.pairs.length) {
      var pairCount = state.api.pairs.length;
      pills.push('<span class="status-pill"><span class="dot"></span>' + pairCount + ' paired device' + (pairCount === 1 ? '' : 's') + '</span>');
    }
    if (state.api.lan_share && state.api.lan_share.active) {
      pills.push('<span class="status-pill warn"><span class="dot"></span>LAN sharing active</span>');
    }
    els['topbar-status'].innerHTML = pills.join('');
  }

  function renderBanner() {
    var enabled = state.api.sources.filter(function (s) { return s.consent === 'enabled'; }).length;
    var attested = state.api.attestation && state.api.attestation.attested;
    if (!enabled && attested) {
      els['onboarding-banner'].innerHTML = '<div><strong>Sole-user attestation recorded</strong>No source is currently enabled. Stored timestamps remain intact; enable a source only when you deliberately choose to collect again.</div><div class="banner-actions"><button type="button" class="btn small accent" data-setup-open>Review setup</button></div>';
    } else if (!enabled) {
      els['onboarding-banner'].innerHTML = '<div><strong>First use</strong>Nothing is collected until you opt in. WebActogram is only for one person&rsquo;s personal, sole-user devices and profiles; shared or family device activity cannot be attributed here.</div><div class="banner-actions"><button type="button" class="btn small accent" data-setup-open>First-use setup</button></div>';
    } else {
      els['onboarding-banner'].innerHTML = '<div><strong>Opted in</strong>Collection is enabled for ' + enabled + ' source' + (enabled === 1 ? '' : 's') + '. Browser history is read retrospectively; live sampling runs only while enabled, configured and this page or the foreground collector is running. Loopback pairing and explicit encrypted LAN sync are included; separate native Android and iOS mobile editions share the timestamp-only sync contract (the iOS source is uncompiled and unverified on this host), with no camera QR scanner, background service, automatic sync or cloud service.</div><div class="banner-actions"><button type="button" class="btn small ghost" data-setup-open>Review setup</button></div>';
    }
  }

  function renderAtlas() {
    var h = state.api.history;
    var first = h.first_observation_utc_us != null ? dateFromUtcUs(h.first_observation_utc_us, state.offset) : null;
    var last = h.last_observation_utc_us != null ? dateFromUtcUs(h.last_observation_utc_us, state.offset) : null;
    els['atlas-subtitle'].textContent = (first && last)
      ? 'Local digital actogram from timestamp-only browser history. Earliest to latest display date in the store: ' + first + ' to ' + last + '. Views are derived and never truncate stored observations.'
      : 'Local digital actogram from timestamp-only browser history. No timestamps are stored yet; enable a personal browser source and Refresh.';
    var occupied = 0;
    state.view.days.forEach(function (d) { occupied += d.occupied_bins; });
    els['atlas-summary'].innerHTML = '<div class="readout-main"><strong>' + esc(h.observation_count) + '</strong> timestamps retained in full history</div>' +
      '<div class="readout-sub">' + esc(occupied) + ' occupied display bins in this view &middot; ' + esc(state.view.range.days) + ' days &middot; ' + esc(state.view.bin_minutes) + '-min bins<br>' + esc(state.view.display_clock_label) + '</div>';
  }

  function renderToolbar() {
    els['range-start'].value = state.rangeStart;
    els['range-end'].value = state.rangeEnd;
    Array.prototype.forEach.call(els['range-presets'].querySelectorAll('button'), function (btn) {
      var p = btn.getAttribute('data-preset');
      var pressed = false;
      if (p === '14d') pressed = state.rangeEnd === latestLocalDate() && state.rangeStart === addDays(state.rangeEnd, -13);
      if (p === '28d') pressed = state.rangeEnd === latestLocalDate() && state.rangeStart === addDays(state.rangeEnd, -27);
      if (p === 'all') {
        var earliest = earliestLocalDate() || state.rangeEnd;
        pressed = state.rangeStart === earliest && state.rangeEnd === latestLocalDate();
      }
      btn.setAttribute('aria-pressed', pressed ? 'true' : 'false');
    });
    Array.prototype.forEach.call(els['bin-controls'].querySelectorAll('button'), function (btn) {
      btn.setAttribute('aria-pressed', Number(btn.getAttribute('data-bin')) === state.binMin ? 'true' : 'false');
    });
    Array.prototype.forEach.call(els['plot-mode'].querySelectorAll('button'), function (btn) {
      var mode = btn.getAttribute('data-mode') === '48';
      btn.setAttribute('aria-pressed', mode === state.doublePlot ? 'true' : 'false');
    });
    var filters = state.api.sources.map(function (s, idx) {
      return '<button type="button" data-source-toggle="' + esc(s.source_id) + '" aria-pressed="' + (state.visible.has(s.source_id) ? 'true' : 'false') + '"><span class="swatch-dot swatch-role-' + (idx % 6) + '"></span>' + esc(s.label) + '</button>';
    }).join('');
    els['source-filter'].innerHTML = filters || '<span class="chip ghost">No sources discovered</span>';
  }

  function renderLegend() {
    var vis = visibleSources();
    var items = vis.map(function (s) {
      return '<span class="legend-item"><span class="swatch-dot swatch-role-' + sourceRole(s.source_id) + '" aria-hidden="true"></span><strong>' + esc(s.label) + '</strong> <span class="muted">lane</span></span>';
    });
    items.push('<span class="legend-item"><span class="sw sw-pc" aria-hidden="true"></span><strong>Direct input</strong> live tick inside window</span>');
    items.push('<span class="legend-item"><span class="sw sw-quiet" aria-hidden="true"></span><strong>Monitored quiet</strong> probe available, no input</span>');
    items.push('<span class="legend-item"><span class="sw sw-missing" aria-hidden="true"></span><strong>Unavailable</strong> probe failed, no sample, or gap</span>');
    items.push('<span class="legend-item"><span class="sw sw-proxy" aria-hidden="true"></span><strong>Indirect history</strong> retrospective timestamp</span>');
    els['legend'].innerHTML = items.join('');
  }

  function laneStateFor(day, sourceId, localBin) {
    var counts = day.counts[sourceId] || [];
    var browserCount = counts[localBin] || 0;
    var live = day.live && day.live[sourceId];
    var direct = live && live.direct_input ? (live.direct_input[localBin] || 0) : 0;
    var quiet = live && live.monitored_quiet ? (live.monitored_quiet[localBin] || 0) : 0;
    var missing = live && live.unavailable ? (live.unavailable[localBin] || 0) : 0;
    if (browserCount > 0) return { state: 'proxy', browserCount: browserCount, direct: direct, quiet: quiet, missing: missing };
    if (direct > 0) return { state: 'input', browserCount: 0, direct: direct, quiet: quiet, missing: missing };
    if (missing > 0) return { state: 'missing', browserCount: 0, direct: direct, quiet: quiet, missing: missing };
    if (quiet > 0) return { state: 'quiet', browserCount: 0, direct: direct, quiet: quiet, missing: missing };
    return { state: 'missing', browserCount: 0, direct: 0, quiet: 0, missing: 0 };
  }
  function laneWords(info) {
    if (info.state === 'proxy') return 'indirect history, ' + info.browserCount + ' timestamp' + (info.browserCount === 1 ? '' : 's');
    if (info.state === 'input') return 'direct input, ' + info.direct + ' live tick' + (info.direct === 1 ? '' : 's');
    if (info.state === 'quiet') return 'monitored quiet, ' + info.quiet + ' live tick' + (info.quiet === 1 ? '' : 's');
    if (info.missing > 0) return 'unavailable, ' + info.missing + ' live tick' + (info.missing === 1 ? '' : 's');
    return 'unavailable, no sample or timestamp recorded';
  }

  function renderGrid() {
    var view = state.view;
    var bin = view.bin_minutes;
    var binsPerDay = view.bins_per_day;
    var doublePlot = state.doublePlot;
    var cols = binsPerDay * (doublePlot ? 2 : 1);
    var vis = visibleSources();
    els['inner'].className = 'actogram-inner cols-' + cols;
    els['inner'].setAttribute('data-cols', String(cols));
    els['inner'].setAttribute('data-double', doublePlot ? '1' : '0');
    var labels = doublePlot ? ['00', '06', '12', '18', '24', '30', '36', '42'] : ['00', '03', '06', '09', '12', '15', '18', '21'];
    els['ruler'].innerHTML = labels.map(function (lb, i) {
      return '<span class="' + (doublePlot && i === 4 ? 'wrap-label' : '') + '">' + lb + '</span>';
    }).join('') + '<span class="ruler-end">' + (doublePlot ? '48' : '24') + '</span>';

    var filterLabel = vis.length === 0 ? 'no sources visible' : vis.map(function (s) { return s.label; }).join(', ');
    els['plot-caption'].innerHTML = '<b>' + esc(view.range.start) + ' to ' + esc(view.range.end) + '</b><span class="sep">/</span>' +
      esc(view.display_clock_label) + '<span class="sep">/</span>' + esc(bin) + '-min bins<span class="sep">/</span>' +
      (doublePlot ? '48-h double plot' : '24-h plot') + '<span class="sep">/</span>' + esc(filterLabel);
    els['plot-extra'].innerHTML = '<span class="plot-badge ochre">Timestamp-only evidence (indirect history and live ticks)</span>';

    if (!view.days.length) {
      els['rows'].innerHTML = '<p class="panel-note">No days in the selected range.</p>';
      return;
    }
    if (!vis.length) {
      els['rows'].innerHTML = '<p class="panel-note">No sources are visible. Turn on a source in the Sources control above to see its lanes.</p>';
      return;
    }
    var latest = latestLocalDate();
    var html = '';
    view.days.forEach(function (day, dayIdx) {
      var dp = dateInfo(day.date);
      var weekStart = dayIdx > 0 && dayIdx % 7 === 0;
      html += '<div class="day-row' + (weekStart ? ' week-start' : '') + (day.date === latest ? ' today-row' : '') + '" data-day="' + esc(day.date) + '">';
      html += '<div class="day-label" title="' + esc(dp.long) + '"><span class="dow">' + dp.dow + '</span><span class="dt">' + dp.dd + '</span><span class="mon">' + dp.mon + '</span>' + (day.date === latest ? '<span class="today-tag">LATEST</span>' : '') + '</div>';
      html += '<div class="row-grid" data-row="' + esc(day.date) + '">';
      for (var col = 0; col < cols; col++) {
        var half = col >= binsPerDay ? 1 : 0;
        var localBin = col % binsPerDay;
        var actualIdx = dayIdx + half;
        var outOfRange = actualIdx >= view.days.length;
        if (outOfRange) {
          html += '<button type="button" class="cell out-of-range" disabled tabindex="-1" aria-hidden="true"><span class="lane st-future' + (vis.length === 1 ? ' solo-lane' : '') + '"></span></button>';
          continue;
        }
        var actualDay = view.days[actualIdx];
        var key = actualDay.date + '|' + localBin;
        var selected = state.selected && state.selected.key === key;
        var cls = 'cell' + (vis.length === 1 ? ' solo' : '') + (selected ? ' selected' : '') + (doublePlot && half === 1 && localBin === 0 ? ' wrap-midnight' : '');
        var ariaParts = [];
        var lanes = '';
        vis.forEach(function (s) {
          var info = laneStateFor(actualDay, s.source_id, localBin);
          lanes += '<span class="lane st-' + info.state + ' lane-role-' + sourceRole(s.source_id) + (vis.length === 1 ? ' solo-lane' : '') + '"></span>';
          ariaParts.push(s.label + ' ' + laneWords(info));
        });
        var startMin = localBin * bin;
        var aria = dp.long + ', ' + clockLabel(startMin) + ' to ' + clockLabel(startMin + bin) + ' on the display clock: ' + ariaParts.join('; ') + '.';
        html += '<button type="button" class="' + cls + '" data-key="' + esc(key) + '" data-date="' + esc(actualDay.date) + '" data-bin-index="' + localBin + '" data-bin-minutes="' + bin + '" data-row-idx="' + dayIdx + '" data-col-idx="' + col + '" aria-current="' + (selected ? 'true' : 'false') + '" aria-label="' + esc(aria) + '" title="' + esc(aria) + '">' + lanes + '</button>';
      }
      html += '</div></div>';
    });
    els['rows'].innerHTML = html;
  }

  function renderInspector() {
    if (!state.selected) {
      els['inspector'].innerHTML = '<div class="panel-head"><div><div class="panel-kicker">Bin inspector</div><h2 class="panel-title">Select a bin to inspect</h2></div><span class="chip ghost">No bin selected</span></div><p class="panel-note">Choose any cell in the actogram. The inspector reports timestamps actually stored for that display bin, the UTC interval and the per-source evidence state. It never fills a gap or calls unavailable time quiet.</p>';
      return;
    }
    var d = state.binDetails;
    var sel = state.selected;
    var sourceRows = '';
    if (d) {
      var byId = {};
      d.sources.forEach(function (s) { byId[s.source_id] = s; });
      var vis = visibleSources();
      var all = state.api.sources;
      if (!d.sources.length && !(d.live_sources && d.live_sources.length)) {
        sourceRows = '<div class="insp-row missing-row"><span class="insp-mark"></span><div><div class="insp-src">Unavailable <small>no timestamp or live sample in bin</small></div><div class="insp-detail"><b>No observation or live sample was recorded in this bin.</b> Absence is unavailable, not monitored quiet and not zero usage.</div></div><span class="chip ghost">Unavailable</span></div>';
      } else {
        all.forEach(function (s) {
          var entry = byId[s.source_id];
          if (!entry) return;
          var hidden = !state.visible.has(s.source_id);
          var times = entry.timestamps.map(function (t) {
            var displayMs = Math.floor((t.timestamp_utc_us + state.offset * 60000000) / 1000);
            var displayTime = new Date(displayMs).toISOString().slice(11, 19);
            return displayTime + ' display / ' + t.timestamp_utc.slice(11, 19) + ' UTC (observed offset: unknown)';
          }).join('; ');
          sourceRows += '<div class="insp-row"><span class="insp-mark ' + (sourceRole(s.source_id) % 2 === 0 ? 'teal' : 'coral') + '"></span>' +
            '<div><div class="insp-src">' + esc(s.label) + ' <small>' + esc(s.evidence_kind) + '</small></div>' +
            '<div class="insp-detail"><b>' + entry.timestamps.length + ' timestamp' + (entry.timestamps.length === 1 ? '' : 's') + ' in this bin.</b> Indirect history proxy; not continuous use or proof of attention.' + (hidden ? ' <em>Hidden by source filter, still stored.</em>' : '') + '</div>' +
            '<div class="bin-times">' + esc(times) + '</div></div><span class="chip ochre">' + entry.timestamps.length + ' indirect</span></div>';
        });
      }
      if (d.live_sources && d.live_sources.length) {
        d.live_sources.forEach(function (entry) {
          var s = sourceById(entry.source_id) || { label: entry.source_id };
          var stateLabels = { direct_input: 'Direct input', monitored_quiet: 'Monitored quiet', unavailable: 'Unavailable' };
          var summary = [];
          var times = entry.timestamps.slice(-16).map(function (t) {
            var displayMs = Math.floor((t.timestamp_utc_us + state.offset * 60000000) / 1000);
            var displayTime = new Date(displayMs).toISOString().slice(11, 19);
            var offsetText = t.observed_offset_minutes == null ? 'unknown' : offsetLabelFromMinutes(t.observed_offset_minutes);
            return displayTime + ' display / ' + t.timestamp_utc.slice(11, 19) + ' UTC ' + stateLabels[t.state] + ' (observed offset ' + offsetText + ')';
          }).join('; ');
          Object.keys(stateLabels).forEach(function (st) {
            if (entry.counts[st]) summary.push(entry.counts[st] + ' ' + stateLabels[st].toLowerCase());
          });
          sourceRows += '<div class="insp-row"><span class="insp-mark ' + (sourceRole(entry.source_id) % 2 === 0 ? 'teal' : 'coral') + '"></span>' +
            '<div><div class="insp-src">' + esc(s.label) + ' <small>live sampling</small></div>' +
            '<div class="insp-detail"><b>' + esc(summary.join(' · ')) + ' in this bin.</b> Direct input is sampled recency inside the window; monitored quiet means the probe was available and no input occurred; unavailable never implies quiet.' + (entry.timestamps.length > 16 ? ' Showing last 16 ticks; full ticks remain in the store and export.' : '') + '</div>' +
            '<div class="bin-times">' + esc(times) + '</div></div><span class="chip ghost">live ticks</span></div>';
        });
      }
    }
    els['inspector'].innerHTML = '<div class="panel-head"><div><div class="panel-kicker">Bin inspector &middot; display clock ' + esc(offsetLabelFromMinutes(state.offset)) + '</div><h2 class="panel-title">' + esc(dateInfo(sel.date).long) + '</h2></div><span class="chip ochre">' + esc(clockLabel(sel.binIndex * sel.binMinutes)) + '&ndash;' + esc(clockLabel((sel.binIndex + 1) * sel.binMinutes)) + '</span></div>' +
      (d ? '<div class="insp-clock"><span>' + esc(d.utc_start) + ' to ' + esc(d.utc_end) + ' UTC</span><span class="utc">&middot; display bin ' + esc(sel.binMinutes) + ' min</span></div>' : '<div class="insp-clock">Loading timestamps...</div>') +
      '<div class="insp-rule"></div>' + (d ? sourceRows : '') +
      '<div class="inspector-foot warn"><span>Browser history converts epoch timestamps to UTC, so its observed offset is unknown. Live ticks store the offset observed at sampling time. The display clock is only a view setting; gaps are never filled or called quiet.</span></div>';
  }

  function renderLinkPanel() {
    var sources = state.api.sources;
    var rows = '';
    if (!sources.length) {
      rows = '<div class="link-empty"><p>No browser history files or live probe sources were found for this platform. Nothing has been read.</p></div>';
    } else {
      rows = '<div class="device-list">' + sources.map(function (s) {
        var action = '';
        if (s.consent === 'off') action = '<button type="button" class="btn accent small" data-setup-open>Opt in</button>';
        if (s.consent === 'paused') action = '<button type="button" class="rec-toggle" data-consent-source="' + esc(s.source_id) + '" data-consent-action="enable"><span class="rec-ico"></span>Resume</button><button type="button" class="btn ghost small" data-consent-source="' + esc(s.source_id) + '" data-consent-action="stop">Stop</button>';
        if (s.consent === 'enabled') action = '<button type="button" class="rec-toggle" data-consent-source="' + esc(s.source_id) + '" data-consent-action="pause"><span class="rec-ico"></span>Pause</button><button type="button" class="btn ghost small" data-consent-source="' + esc(s.source_id) + '" data-consent-action="stop">Stop</button>';
        var first = s.first_observation_utc_us != null ? dateFromUtcUs(s.first_observation_utc_us, state.offset) : 'none';
        var last = s.last_observation_utc_us != null ? dateFromUtcUs(s.last_observation_utc_us, state.offset) : 'none';
        var summary = s.is_live
          ? ('Live sampling source &middot; ' + esc(s.consent === 'enabled' ? 'foreground sampling active while configured' : 'sampling inactive') + '<br>Status: ' + esc(STATUS_LABEL[s.status] || s.status) + (s.last_acquired_utc_us ? ' &middot; last tick ' + esc(new Date(Math.floor(s.last_acquired_utc_us / 1000)).toISOString().replace('T', ' ').slice(0, 19)) + ' UTC' : ''))
          : (esc(s.observation_count) + ' timestamps stored &middot; earliest ' + esc(first) + ' &middot; latest ' + esc(last) + '<br>Status: ' + esc(STATUS_LABEL[s.status] || s.status) + (s.last_acquired_utc_us ? ' &middot; last refresh ' + esc(new Date(Math.floor(s.last_acquired_utc_us / 1000)).toISOString().replace('T', ' ').slice(0, 19)) + ' UTC' : ''));
        var liveControls = '';
        if (s.is_live) {
          var cfg = s.live_config;
          var current = cfg ? cfg.cadence_seconds : 15;
          var opts = [5, 15, 30, 60].map(function (v) {
            return '<option value="' + v + '"' + (v === current ? ' selected' : '') + '>' + v + ' s</option>';
          }).join('');
          liveControls = '<div class="live-controls"><label class="tool-label" for="live-cad-' + esc(s.source_id) + '">Poll / window</label><select class="input" id="live-cad-' + esc(s.source_id) + '" data-live-select="' + esc(s.source_id) + '">' + opts + '</select>' +
            '<button type="button" class="btn ghost small" data-live-config="' + esc(s.source_id) + '"' + (s.consent === 'enabled' ? '' : ' disabled') + '>Save cadence</button>' +
            '<button type="button" class="btn ghost small" data-live-sample="' + esc(s.source_id) + '"' + (s.consent === 'enabled' && cfg ? '' : ' disabled') + '>Sample now</button>' +
            '<span class="live-state-chip">' + (cfg ? ('cadence ' + cfg.cadence_seconds + 's &middot; window ' + cfg.window_seconds + 's') : 'not configured') + '</span>' +
            (s.capability && s.capability.code ? '<span class="live-state-chip">' + esc(s.capability.code) + '</span>' : '') + '</div>';
        }
        return '<div class="device-row"><span class="device-dot ' + (sourceRole(s.source_id) % 2 === 0 ? 'teal' : 'coral') + '"></span>' +
          '<div><div class="device-name">' + esc(s.label) + '<small>' + esc(s.family) + ' &middot; ' + esc(s.evidence_kind) + '</small></div>' +
          '<div class="device-sub">' + summary + '</div>' +
          '<div class="source-capability">' + esc(s.capability_note) + '</div>' + liveControls + '</div>' +
          '<div class="device-actions"><span class="source-consent ' + esc(s.consent) + '">' + esc(CONSENT_LABEL[s.consent] || s.consent) + '</span>' + action + '</div></div>';
      }).join('') + '</div>';
    }
    els['link-panel'].innerHTML = '<div class="panel-head"><div><div class="panel-kicker">Record &amp; sources</div><h2 class="panel-title">One person&rsquo;s timestamp-only record</h2></div><button type="button" class="btn ghost small" id="panel-refresh">Refresh enabled</button></div>' +
      rows +
      '<div class="inspector-foot"><span>Sole-user scope: shared or family device profiles are not attributable to one person here. Pausing or stopping collection never deletes stored timestamps. Live samples run only while enabled, configured and this page or the foreground collector is running; closed, paused or OS-suspended periods remain gaps, not quiet.</span></div>';
  }

  function renderTapePanel() {
    var sources = state.api.sources;
    var liveSources = sources.filter(function (s) { return s.is_live; });
    var tape = state.liveTape || { ticks: [], runs: [] };
    var liveRows = liveSources.map(function (s) {
      var items = (tape.ticks || []).filter(function (item) { return item.source_id === s.source_id; });
      var cells = items.map(function (item) {
        if (item.gap) {
          return '<span class="poll gap" title="No sample between ticks (paused, stopped, collector closed or OS suspended); not quiet"></span>';
        }
        var iso = new Date(Math.floor(item.timestamp_utc_us / 1000)).toISOString().replace('.000Z', 'Z');
        var cls = item.state === 'direct_input' ? 'poll input p-primary' : (item.state === 'monitored_quiet' ? 'poll quiet' : 'poll missing');
        var offset = item.observed_offset_minutes == null ? 'unknown' : offsetLabelFromMinutes(item.observed_offset_minutes);
        return '<span class="' + cls + '" title="' + esc(iso + ' · ' + item.state + ' · cadence ' + item.cadence_seconds + 's · window ' + item.window_seconds + 's · observed offset ' + offset) + '"></span>';
      }).join('');
      var runs = (tape.runs || []).filter(function (run) { return run.source_id === s.source_id; });
      var runPills = runs.slice(-6).map(function (run) {
        var iso = new Date(Math.floor(run.start_utc_us / 1000)).toISOString().slice(11, 19);
        return '<span class="run-pill">' + esc(iso) + ' UTC &middot; <b>' + esc(run.state) + '</b> &times; ' + run.tick_count + ' ticks (' + run.cadence_seconds + 's)</span>';
      }).join('');
      var cfg = s.live_config;
      return '<div class="tape-row"><div class="tape-src"><span class="nm"><span class="swatch-dot swatch-role-' + sourceRole(s.source_id) + '"></span>' + esc(s.label) + '</span>' +
        '<span class="meta">' + (cfg ? ('poll ' + cfg.cadence_seconds + 's &middot; window ' + cfg.window_seconds + 's') : 'configure poll cadence') + ' &middot; ' + esc(CONSENT_LABEL[s.consent] || s.consent) + '</span></div>' +
        '<div class="tape-track-wrap">' + (cells ? '<div class="tape-track polls-60" role="img" aria-label="Recent live sampling ticks; gaps are not quiet">' + cells + '</div>' : '<p class="panel-note">No live ticks yet. Enable this source, save a cadence and let the page or foreground collector run; no sample is invented while closed or paused.</p>') +
        (runs.length ? '<div class="tape-runs">' + runPills + '</div>' : '') + '</div></div>';
    }).join('');
    var browserRows = sources.filter(function (s) { return !s.is_live; }).map(function (s) {
      var first = s.first_observation_utc_us != null ? new Date(Math.floor(s.first_observation_utc_us / 1000)).toISOString().replace('.000Z', 'Z') : 'none';
      var last = s.last_observation_utc_us != null ? new Date(Math.floor(s.last_observation_utc_us / 1000)).toISOString().replace('.000Z', 'Z') : 'none';
      return '<div class="tape-summary-row"><div><strong>' + esc(s.label) + '</strong> <span class="meta">' + esc(s.family) + ' &middot; ' + esc(s.evidence_kind) + ' &middot; irregular historical events (no polling cadence)</span></div>' +
        '<div class="meta">earliest ' + esc(first) + ' &middot; latest ' + esc(last) + ' &middot; ' + esc(s.observation_count) + ' stored &middot; ' + esc(CONSENT_LABEL[s.consent] || s.consent) + '</div></div>';
    }).join('');
    els['tape-panel'].innerHTML = '<div class="tape-head"><div><div class="panel-kicker">Coverage &amp; acquisition record</div><h2 class="panel-title">Sampling tape and source coverage</h2></div><span class="chip ghost">No simulated polls</span></div>' +
      '<p class="panel-note">Live ticks are real measured sampling windows stored as lossless runs: solid = direct input evidence, grey = monitored quiet, hatch = unavailable probe result, and striped gap = no sample at all (paused, stopped, page/collector closed or OS suspended). A gap is never quiet, and retrospective browser timestamps never become quiet coverage.</p>' +
      (liveRows ? '<div class="tape-rows">' + liveRows + '</div>' : '<p class="panel-note">No live probe source is available in this build for the current platform session.</p>') +
      '<div class="tape-rows">' + (browserRows || '<p class="panel-note">No browser history sources discovered yet.</p>') + '</div>' +
      '<div class="tape-fields"><strong>Allowlisted fields:</strong><span class="field-chips">' +
      ['device_id', 'source_id', 'evidence_kind', 'state', 'timestamp_utc_us', 'observed_offset_minutes', 'cadence_seconds', 'window_seconds', 'acquired_utc_us'].map(function (f) { return '<span class="field-chip">' + esc(f) + '</span>'; }).join('') +
      '</span><strong>Never collected:</strong><span class="field-chips">' +
      ['titles', 'URLs', 'page or media content', 'key values', 'cursor positions', 'application names', 'profile paths'].map(function (f) { return '<span class="field-chip never">' + esc(f) + '</span>'; }).join('') +
      '</span></div>';
  }

  function showDialog(dialog) {
    if (!dialog.open) dialog.showModal();
  }
  function closeDialog(dialog) { if (dialog.open) dialog.close(); }

  function renderSetup() {
    var s = state.setup;
    var sources = state.api.sources;
    var sourceRows = sources.length ? sources.map(function (src) {
      var enabled = src.consent === 'enabled';
      var checked = enabled || s.selected.has(src.source_id);
      return '<label class="setup-source-row"><input type="checkbox" data-setup-source="' + esc(src.source_id) + '"' + (checked ? ' checked' : '') + (enabled ? ' disabled' : '') + '>' +
        '<span><strong>' + esc(src.label) + '</strong><span class="source-consent ' + esc(src.consent) + '">' + esc(CONSENT_LABEL[src.consent] || src.consent) + '</span>' +
        '<span class="source-capability">' + esc(src.capability_note) + '</span></span></label>';
    }).join('') : '<div class="setup-refusal">No supported browser history files were found in the standard locations for this platform. Nothing can be opted in yet; no profile was read.</div>';
    var sole = s.choice === 'sole';
    var shared = s.choice === 'shared';
    var canSubmit = sole && s.selected.size > 0;
    els['setup-dialog'].innerHTML = '<div class="modal-frame"><div class="modal-head"><div><div class="modal-kicker">Deliberate opt-in &middot; one person only</div><h2 class="modal-title" id="setup-title">First-use setup</h2><p class="modal-sub">WebActogram serves one person using their own personal, sole-user devices and profiles. It cannot distinguish people sharing a device, so shared or family device histories are refused rather than guessed.</p></div><button type="button" class="modal-close" data-close-dialog aria-label="Close setup">&times;</button></div>' +
      '<div class="modal-body">' +
      '<p class="setup-p">Confirm the scope of the devices and browser profiles you want to include. Collection stays off until you explicitly enable a source, and you can pause or stop at any time without deleting stored timestamps. The sole-user attestation is recorded locally with the enable action so a raw API call cannot skip onboarding.' + (state.api.attestation && state.api.attestation.attested ? ' <span class="chip teal">Sole-user attestation already recorded on this device</span>' : '') + '</p>' +
      '<div class="choice-cards"><button type="button" class="choice-card" data-setup-choice="sole" aria-pressed="' + (sole ? 'true' : 'false') + '"><strong><span class="radio"></span>My personal sole-user devices</strong><span>I am the only person using these devices and profiles; their activity can be attributed to me.</span></button>' +
      '<button type="button" class="choice-card" data-setup-choice="shared" aria-pressed="' + (shared ? 'true' : 'false') + '"><strong><span class="radio"></span>Shared or family device</strong><span>More than one person uses this device or profile; activity cannot be attributed to one person.</span></button></div>' +
      (shared ? '<div class="setup-refusal"><strong>Collection refused for shared or family devices.</strong> Pooling their activity under one person would fabricate attribution and violate the privacy boundary. No source will be enabled from this choice.</div>' : '') +
      (sole ? '<h3 class="setup-h2">Choose sources to enable</h3><p class="setup-p">Each selected source uses a narrow read-only timestamp query or timestamp-only recency probe. No URL, title, page text, application identity, key value or cursor position is selected, stored, logged or exported.</p><div class="setup-source-list">' + sourceRows + '</div>' +
        '<div class="setup-capability"><h4>Included in this build</h4><p>Retrospective browser history formats on Windows, macOS and Linux (Chromium-family profiles, Firefox and Safari) plus timestamp-only live sampling with explicit poll cadence/window and sampling tape. Windows uses GetLastInputInfo recency without hooks or key content; Linux reports real unavailability when the session has no portable input-recency API; the macOS ioreg HIDIdleTime fallback is capability-qualified and unverified on a real Mac. Direct input, monitored quiet, unavailable and indirect history remain distinct states, and views or exports never delete stored history. Explicit loopback pairing is the default; per-session local-network sharing can be enabled for a private LAN interface and uses ephemeral X25519 with ChaCha20/HMAC authenticated encryption, locally generated QR, short-lived single-use code and replay rejection.</p></div>' +
        '<div class="setup-capability"><h4>Current scope and remaining limits &mdash; shown honestly, not simulated</h4><p>Desktop builds include loopback pairing and explicit encrypted LAN sync with separate personal and participant mobile editions for the timestamp-only sync contract: Android debug builds are verified by the accepted 26-check synthetic E2E (Android joining a desktop invite), while iOS source remains uncompiled and unverified on this host. Not included: camera QR scanning, background or automatic sync, cloud service, verified real Android Usage Access OS event ingestion, verified desktop-joining-Android/reverse pairing or independent two-host physical LAN/firewall traversal, and a foreground-launched background service option. Optional personal-only research/screening layers remain separate later milestones, not shipped or validated. Live samples run only while enabled, configured and this page or the foreground collector is running; closed or OS-suspended periods stay gaps. No placeholder input generator, fake QR code or inert short code is shipped.</p></div>' : '') +
      '</div><div class="modal-foot"><div class="note">WebActogram is not a medical device and does not diagnose, score or validate sleep. Missing browser periods and live sampling gaps are unavailable, not quiet.</div><div class="right"><button type="button" class="btn ghost" data-close-dialog>Cancel</button><button type="button" class="btn accent" id="setup-submit"' + (canSubmit ? '' : ' disabled') + '>Enable selected sources</button></div></div></div>';
  }

  function renderInvite() {
    var pairs = (state.api && state.api.pairs) || [];
    var devices = (state.api && state.api.paired_devices) || [];
    var pairing = (state.api && state.api.pairing) || { loopback_only: true, lan_exposure: false, transport_security: 'loopback HTTP only' };
    var lan = (state.api && state.api.lan_share) || { active: false, hosts: [] };
    var lanHtml = '';
    if (lan.active) {
      var remaining = Math.max(0, Number(lan.remaining_seconds || 0));
      lanHtml = '<div class="setup-capability"><h4>Local-network sharing active &middot; encrypted transport</h4><p><strong>' + esc(lan.base_url) + '</strong> is the active LAN pairing URL for this session. Expires in ' + esc(remaining) + ' s or when you stop sharing. ' + esc(lan.security) + '. <button type="button" class="btn ghost small" id="lan-disable">Stop sharing</button></p><p class="source-capability">' + esc(lan.firewall_guidance) + '</p></div>';
    } else {
      var hostOpts = (lan.hosts || []).map(function (h) { return '<option value="' + esc(h) + '">' + esc(h) + '</option>'; }).join('');
      lanHtml = '<div class="setup-capability"><h4>Local-network sharing is off &middot; standalone loopback only</h4><p>Default launch binds only 127.0.0.1. You can explicitly enable a per-session listener on one private LAN interface for encrypted pairing and sync with another device. ' + esc(lan.firewall_guidance || 'No firewall rule is modified.') + '</p>' +
        ((lan.hosts && lan.hosts.length) ? '<div class="live-controls"><label class="tool-label" for="lan-host">LAN interface</label><select class="input" id="lan-host">' + hostOpts + '</select><button type="button" class="btn accent small" id="lan-enable">Enable LAN sharing for 30 min</button><span class="chip ghost">Explicit opt-in</span></div>' : '<p class="source-capability">No private local-network interface was discovered; LAN sharing cannot be enabled on this machine right now. Loopback pairing remains available.</p>') + '</div>';
    }
    var pairRows = pairs.length ? pairs.map(function (pair) {
      var last = pair.last_sync_utc_us ? new Date(Math.floor(pair.last_sync_utc_us / 1000)).toISOString().replace('T', ' ').slice(0, 19) + ' UTC' : 'never';
      return '<div class="device-row"><span class="device-dot coral"></span><div><div class="device-name">' + esc(pair.peer_label) + '<small>' + esc(pair.peer_device_id) + '</small></div>' +
        '<div class="device-sub">Pair ' + esc(pair.pair_id) + ' &middot; sync status: <b>' + esc(pair.last_sync_status || 'not synced yet') + '</b> &middot; last sync ' + esc(last) + ' &middot; imported ' + esc(pair.last_imported) + ' &middot; exported ' + esc(pair.last_exported) + '<br>Peer URL ' + esc(pair.peer_base_url) + '</div></div>' +
        '<div class="device-actions"><button type="button" class="btn accent small" data-sync-now="' + esc(pair.pair_id) + '">Sync now</button></div></div>';
    }).join('') : '<p class="panel-note">No paired devices yet. Create an invite here, then enter its URL and short code on the other WebActogram instance (or show the QR). Pairing works in either direction.</p>';
    var deviceRows = devices.map(function (dev) {
      return '<span class="chip ghost">' + esc(dev.device_id) + (dev.local ? ' (this device)' : ' (paired)') + ' &middot; ' + esc(dev.observation_count || 0) + ' timestamps &middot; ' + esc(dev.live_tick_count || 0) + ' live ticks</span>';
    }).join(' ');
    var invite = state.invite;
    var inviteHtml = invite ? (
      '<div class="pair-host-top"><div><div class="qr-box">' + invite.qr_svg + '</div><div class="qr-caption">Local QR &middot; offline generated</div></div>' +
      '<div class="invite-facts"><div class="fact-line"><span class="k">Manual URL</span><span class="v"><strong>' + esc(invite.url) + '</strong></span></div>' +
      '<div class="fact-line"><span class="k">Short code &middot; single use &middot; expires in 5 minutes</span><span class="v"><strong>' + esc(invite.code) + '</strong></span></div>' +
      '<div class="fact-line"><span class="k">Transport</span><span class="v">' + esc(invite.transport === 'lan' ? 'Encrypted local-network transport (active LAN URL)' : 'Loopback only (default, same machine)') + ' &middot; ' + esc(invite.security) + '</span></div>' +
      '<div class="fact-line"><span class="k">QR payload</span><span class="v">' + esc(invite.payload) + '</span></div></div></div>' +
      '<ol class="invite-steps"><li><span class="num">1</span><span>On the other instance open <b>Invite device</b> and enter this URL and short code in the join form, or use the QR when a supported scanner is available.</span></li><li><span class="num">2</span><span>The code is single-use, short-lived and stored hashed here. ' + (invite.transport === 'lan' ? 'LAN peers must run both devices on the same trusted local network; the other device can join directly, and enabling sharing there too allows symmetric sync.' : 'Loopback invites work only on this machine; enable LAN sharing for a pairing URL reachable by another device.') + '</span></li></ol>'
    ) : '<p class="panel-note">No active invite. Creating one is an explicit pairing action; it shows a locally generated QR, manual loopback URL and short-lived single-use code. No external service is contacted.</p>';
    els['invite-dialog'].innerHTML = '<div class="modal-frame"><div class="modal-head"><div><div class="modal-kicker">Explicit opt-in pairing &middot; loopback or encrypted LAN</div><h2 class="modal-title">Invite device</h2><p class="modal-sub">Pair this device with another WebActogram instance. Default launch stays loopback-only; enabling local-network sharing for a session exposes one private LAN interface and uses ephemeral X25519 handshakes with ChaCha20 + HMAC authenticated encryption. No external service, internet dependency, plaintext LAN transport or automatic firewall change is used.</p></div><button type="button" class="modal-close" data-close-dialog aria-label="Close pairing">&times;</button></div>' +
      '<div class="modal-body"><p class="panel-note pair-note">This device: <strong>' + esc(state.api.device_id) + '</strong> &middot; ' + esc(pairing.transport_security) + '</p>' + lanHtml +
      (deviceRows ? '<div class="export-fields">' + deviceRows + '</div>' : '') +
      '<div class="pair-grid"><div class="pair-col host"><div class="pair-col-kicker"><span class="step-no">Host / either direction</span><span class="chip teal">Local QR + URL + code</span></div><h3>Invite a device</h3>' +
      '<button type="button" class="btn accent small" id="pair-create">Create local invite</button>' + inviteHtml + '</div>' +
      '<div class="pair-col peer"><div class="pair-col-kicker"><span class="step-no">Join an invite</span><span class="chip ghost">Manual URL + short code</span></div><h3>Pair and sync now</h3>' +
      '<label class="tool-label" for="pair-url">Inviter URL (active LAN URL or loopback URL)</label><input class="date-input pair-input" id="pair-url" type="text" placeholder="wa-lan://192.168.1.10:PORT or http://127.0.0.1:PORT" autocomplete="off">' +
      '<label class="tool-label" for="pair-code">Short code</label><input class="date-input pair-input" id="pair-code" type="text" placeholder="16-character code" autocomplete="off">' +
      '<div class="live-controls"><button type="button" class="btn primary small" id="pair-join">Pair and sync</button><span class="chip ghost">Explicit action required</span></div>' +
      '<p class="source-capability">Only allowlisted timestamps, live sampling runs, cadence, observed offsets and pseudonymous device provenance are exchanged. Unpaired, malformed, stale and replayed requests are rejected. Same-bin events from different devices are shown with per-device provenance, never labeled simultaneous.</p></div></div>' +
      '<h3 class="setup-h2 pair-devices-title">Paired devices</h3><div class="device-list">' + pairRows + '</div></div>' +
      '<div class="modal-foot"><div class="note">Local data remains usable offline and is never deleted by pairing or a failed sync; an offline peer is retried on reconnect and deduplicated idempotently.</div><div class="right"><button type="button" class="btn ghost" data-close-dialog>Close</button></div></div></div>';
  }

  function renderExport() {
    var h = state.api.history;
    var fields = ['device_id', 'source_id', 'evidence_kind', 'timestamp_utc', 'timestamp_utc_us', 'observed_offset_minutes', 'cadence_seconds', 'acquired_utc_us'];
    els['export-dialog'].innerHTML = '<div class="modal-frame"><div class="modal-head"><div><div class="modal-kicker">Local export &middot; full history</div><h2 class="modal-title">Export stored observations</h2><p class="modal-sub">Exports always include every stored observation regardless of the current date view. Fields are allowlisted: no titles, URLs, page or media content, application names, keys, cursor positions or profile paths can appear.</p></div><button type="button" class="modal-close" data-close-dialog aria-label="Close export">&times;</button></div>' +
      '<div class="modal-body"><p class="panel-note">Stored observations: <strong>' + esc(h.observation_count) + '</strong>. Observations in the current view: <strong>' + esc(state.view ? state.view.view_observation_count : 0) + '</strong>. Exported record count: <strong>' + esc(h.observation_count) + '</strong> (full store).</p>' +
      '<div class="export-fields">' + fields.map(function (f) { return '<span class="field-chip">' + esc(f) + '</span>'; }).join('') + '</div>' +
      '<p class="panel-note">Missing observed offsets are exported as null (empty in CSV), never filled from the display clock. Timestamps are UTC; provenance identifies the pseudonymous local device and logical source. JSON also includes lossless live sampling runs and cadence/window configuration; CSV lists the stored browser observation rows.</p>' +
      '<p class="panel-note">Graph exports show the current derived view (range, bin size, 24/48 h, visible sources) and never alter stored observations. SVG is standalone with no scripts, links or external references.</p>' +
      '<div class="export-actions"><button type="button" class="btn ghost" id="download-svg">Download SVG graph</button><button type="button" class="btn ghost" id="download-png">Download PNG graph</button><button type="button" class="btn accent" id="download-json">Download JSON</button><button type="button" class="btn primary" id="download-csv">Download CSV</button></div></div>' +
      '<div class="modal-foot"><div class="note">Exports are generated locally and never uploaded or shared automatically.</div><div class="right"><button type="button" class="btn ghost" data-close-dialog>Close</button></div></div></div>';
  }

  function downloadExport(fmt) {
    fetch('/api/export?format=' + encodeURIComponent(fmt), { headers: { 'X-WebActogram-Token': TOKEN } }).then(function (res) {
      if (!res.ok) throw new Error('export failed (' + res.status + ')');
      return res.text();
    }).then(function (text) {
      if (fmt === 'json') text = JSON.stringify(JSON.parse(text), null, 2);
      var blob = new Blob([text], { type: fmt === 'csv' ? 'text/csv' : 'application/json' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = 'webactogram-observations-all.' + fmt;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
      toast('Exported all ' + state.api.history.observation_count + ' stored observations as ' + fmt.toUpperCase() + '.');
    }).catch(function (err) { toast(err.message); });
  }

  function xmlEscape(value) {
    return String(value == null ? '' : value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function buildActogramSvg() {
    var view = state.view;
    if (!view) throw new Error('No actogram view is loaded');
    var bin = view.bin_minutes;
    var binsPerDay = view.bins_per_day;
    var doublePlot = state.doublePlot;
    var cols = binsPerDay * (doublePlot ? 2 : 1);
    var vis = visibleSources();
    var colors = ['#0C6B63', '#CE522B', '#9A6A12', '#5E6A6D', '#6D5A8E', '#2F6C8E'];
    var cellW = 10;
    var cellH = 18;
    var labelW = 92;
    var top = 74;
    var rowH = cellH + 2;
    var chartW = cols * cellW;
    var width = labelW + chartW + 24;
    var height = top + view.days.length * rowH + 54;
    var parts = [];
    parts.push('<svg xmlns="http://www.w3.org/2000/svg" width="' + width + '" height="' + height + '" viewBox="0 0 ' + width + ' ' + height + '" role="img" aria-label="WebActogram digital actogram graph">');
    parts.push('<defs><pattern id="waHatch" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="4" height="4" fill="#D8D4C8"/><line x1="0" y1="0" x2="0" y2="4" stroke="#666E69" stroke-width="1"/></pattern></defs>');
    parts.push('<rect width="' + width + '" height="' + height + '" fill="#F7F3EA"/>');
    parts.push('<text x="16" y="26" font-family="Georgia, serif" font-size="20" font-weight="700" fill="#13201D">WebActogram digital actogram</text>');
    parts.push('<text x="16" y="45" font-family="Consolas, monospace" font-size="10" fill="#33433F">' + xmlEscape(view.range.start + ' to ' + view.range.end + ' / ' + view.display_clock_label + ' / ' + bin + '-min bins / ' + (doublePlot ? '48-h double plot' : '24-h plot')) + '</text>');
    var legendX = 16;
    parts.push('<rect x="' + legendX + '" y="54" width="14" height="10" fill="#0C6B63"/><text x="' + (legendX + 18) + '" y="63" font-family="Consolas, monospace" font-size="9" fill="#33433F">Direct input</text>');
    legendX += 86;
    parts.push('<rect x="' + legendX + '" y="54" width="14" height="10" fill="#E8E3D6" stroke="#CFC8B8"/><text x="' + (legendX + 18) + '" y="63" font-family="Consolas, monospace" font-size="9" fill="#33433F">Monitored quiet</text>');
    legendX += 104;
    parts.push('<rect x="' + legendX + '" y="54" width="14" height="10" fill="url(#waHatch)"/><text x="' + (legendX + 18) + '" y="63" font-family="Consolas, monospace" font-size="9" fill="#33433F">Unavailable / gap</text>');
    legendX += 112;
    parts.push('<rect x="' + legendX + '" y="54" width="14" height="10" fill="#F3EDDF" stroke="#9A6A12" stroke-dasharray="2 2"/><circle cx="' + (legendX + 7) + '" cy="59" r="2.5" fill="none" stroke="#9A6A12"/><text x="' + (legendX + 18) + '" y="63" font-family="Consolas, monospace" font-size="9" fill="#33433F">Indirect history</text>');
    var rulerLabels = doublePlot ? ['00', '06', '12', '18', '24', '30', '36', '42'] : ['00', '03', '06', '09', '12', '15', '18', '21'];
    rulerLabels.forEach(function (lb, i) {
      var x = labelW + Math.round(chartW * i / rulerLabels.length);
      parts.push('<text x="' + x + '" y="' + (top - 6) + '" font-family="Consolas, monospace" font-size="8" fill="#5F6D67">' + lb + 'h</text>');
    });
    view.days.forEach(function (day, dayIdx) {
      var y = top + dayIdx * rowH;
      var dp = dateInfo(day.date);
      parts.push('<text x="8" y="' + (y + 12) + '" font-family="Consolas, monospace" font-size="9" fill="#33433F">' + xmlEscape(dp.dow + ' ' + dp.dd + ' ' + dp.mon) + '</text>');
      for (var col = 0; col < cols; col++) {
        var half = col >= binsPerDay ? 1 : 0;
        var localBin = col % binsPerDay;
        var actualIdx = dayIdx + half;
        if (actualIdx >= view.days.length) continue;
        var actualDay = view.days[actualIdx];
        var x = labelW + col * cellW;
        if (!vis.length) {
          parts.push('<rect x="' + x + '" y="' + y + '" width="' + (cellW - 1) + '" height="' + (cellH - 1) + '" fill="url(#waHatch)"/>');
          continue;
        }
        var laneH = Math.max(3, Math.floor((cellH - vis.length + 1) / vis.length));
        vis.forEach(function (s, laneIdx) {
          var info = laneStateFor(actualDay, s.source_id, localBin);
          var ly = y + laneIdx * laneH;
          var lw = cellW - 2;
          var lh = Math.max(2, laneH - 1);
          var color = colors[sourceRole(s.source_id) % colors.length];
          if (info.state === 'proxy') {
            parts.push('<rect x="' + x + '" y="' + ly + '" width="' + lw + '" height="' + lh + '" fill="#F3EDDF" stroke="#CFC8B8" stroke-width="0.5"/>');
            parts.push('<circle cx="' + (x + lw / 2) + '" cy="' + (ly + lh / 2) + '" r="' + Math.max(1.2, lh / 3) + '" fill="none" stroke="' + color + '" stroke-width="1"/>');
          } else if (info.state === 'input') {
            parts.push('<rect x="' + x + '" y="' + ly + '" width="' + lw + '" height="' + lh + '" fill="' + color + '"/>');
            parts.push('<line x1="' + (x + lw * 0.3) + '" y1="' + (ly + lh / 2) + '" x2="' + (x + lw * 0.7) + '" y2="' + (ly + lh / 2) + '" stroke="#FFFFFF" stroke-width="1"/>');
          } else if (info.state === 'quiet') {
            parts.push('<rect x="' + x + '" y="' + ly + '" width="' + lw + '" height="' + lh + '" fill="#E8E3D6" stroke="#CFC8B8" stroke-width="0.5"/>');
            parts.push('<circle cx="' + (x + lw / 2) + '" cy="' + (ly + lh / 2) + '" r="0.8" fill="#5F6D67"/>');
          } else {
            parts.push('<rect x="' + x + '" y="' + ly + '" width="' + lw + '" height="' + lh + '" fill="url(#waHatch)" stroke="#CFC8B8" stroke-width="0.4"/>');
          }
        });
      }
    });
    parts.push('<text x="16" y="' + (height - 18) + '" font-family="Consolas, monospace" font-size="9" fill="#5F6D67">' + xmlEscape('Derived display view; stored observations are unchanged. Missing periods and gaps are unavailable, never quiet.') + '</text>');
    parts.push('</svg>');
    return parts.join('');
  }

  function downloadBlob(blob, filename) {
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  function actogramFilename(ext) {
    return 'webactogram-actogram-' + state.view.range.start + '_' + state.view.range.end + '.' + ext;
  }

  function downloadSvgGraph() {
    try {
      var svg = buildActogramSvg();
      downloadBlob(new Blob([svg], { type: 'image/svg+xml' }), actogramFilename('svg'));
      toast('Downloaded SVG graph of the current view (stored observations unchanged).');
    } catch (err) { toast(err.message); }
  }

  function downloadPngGraph() {
    try {
      var svg = buildActogramSvg();
      var widthMatch = svg.match(/width="(\d+)"/);
      var heightMatch = svg.match(/height="(\d+)"/);
      var width = widthMatch ? Number(widthMatch[1]) : 1200;
      var height = heightMatch ? Number(heightMatch[1]) : 800;
      var img = new Image();
      img.onload = function () {
        var canvas = document.createElement('canvas');
        canvas.width = width * 2;
        canvas.height = height * 2;
        var ctx = canvas.getContext('2d');
        ctx.scale(2, 2);
        ctx.drawImage(img, 0, 0, width, height);
        canvas.toBlob(function (blob) {
          if (!blob) { toast('PNG graph export failed.'); return; }
          downloadBlob(blob, actogramFilename('png'));
          toast('Downloaded PNG graph of the current view (stored observations unchanged).');
        }, 'image/png');
      };
      img.onerror = function () { toast('PNG graph rendering failed.'); };
      img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
    } catch (err) { toast(err.message); }
  }

  function doRefresh() {
    var btn = document.getElementById('btn-refresh');
    if (btn) btn.disabled = true;
    api('/api/refresh', { method: 'POST', body: '{}' }).then(function (result) {
      return loadState().then(function () { if (!state.rangeTouched) applyDefaultRange(); return loadView(); }).then(function () {
        var enabled = result.results.filter(function (r) { return r.status !== 'skipped'; });
        if (!enabled.length) toast('No sources are enabled. Open First-use setup to opt in.');
        else {
          var inserted = enabled.reduce(function (n, r) { return n + (r.inserted || 0); }, 0);
          var dup = enabled.reduce(function (n, r) { return n + (r.duplicates || 0); }, 0);
          var errors = enabled.filter(function (r) { return r.status !== 'ok'; });
          toast('Refresh complete: ' + inserted + ' new timestamp' + (inserted === 1 ? '' : 's') + ', ' + dup + ' already stored' + (errors.length ? '; source status: ' + errors.map(function (r) { return r.label + ' ' + (STATUS_LABEL[r.status] || r.status); }).join(', ') : '') + '.');
        }
      });
    }).catch(function (err) { toast(err.message); }).then(function () { if (btn) btn.disabled = false; });
  }

  function selectCell(button) {
    if (!button || button.disabled) return;
    state.selected = {
      key: button.getAttribute('data-key'),
      date: button.getAttribute('data-date'),
      binIndex: Number(button.getAttribute('data-bin-index')),
      binMinutes: Number(button.getAttribute('data-bin-minutes'))
    };
    state.binDetails = null;
    renderGrid();
    renderInspector();
    var params = new URLSearchParams({ date: state.selected.date, bin: String(state.selected.binMinutes), index: String(state.selected.binIndex), offset: String(state.offset) });
    api('/api/bin?' + params.toString()).then(function (details) {
      if (state.selected && state.selected.key === button.getAttribute('data-key')) {
        state.binDetails = details;
        renderInspector();
      }
    }).catch(function (err) { toast(err.message); });
  }

  function bindEvents() {
    document.addEventListener('click', function (e) {
      var target = e.target.closest ? e.target.closest('button, [data-close-dialog]') : null;
      if (!target) return;
      if (target.hasAttribute('data-close-dialog')) {
        var dlg = target.closest('dialog');
        if (dlg) closeDialog(dlg);
        return;
      }
      if (target.id === 'btn-setup' || target.hasAttribute('data-setup-open')) { state.setup = { choice: null, selected: new Set() }; renderSetup(); showDialog(els['setup-dialog']); return; }
      if (target.id === 'btn-invite') { renderInvite(); showDialog(els['invite-dialog']); return; }
      if (target.id === 'btn-export') { renderExport(); showDialog(els['export-dialog']); return; }
      if (target.id === 'btn-refresh' || target.id === 'panel-refresh') { doRefresh(); return; }
      if (target.id === 'setup-submit') {
        if (!state.setup.choice || state.setup.choice !== 'sole' || !state.setup.selected.size) return;
        var ids = Array.from(state.setup.selected);
        api('/api/attest', { method: 'POST', body: JSON.stringify({ choice: 'sole' }) })
          .then(function () {
            return Promise.all(ids.map(function (id) { return api('/api/consent', { method: 'POST', body: JSON.stringify({ source_id: id, action: 'enable' }) }); }));
          })
          .then(function () { closeDialog(els['setup-dialog']); toast('Opted in to ' + ids.length + ' source' + (ids.length === 1 ? '' : 's') + '. Press Refresh to read retrospective timestamps.'); return reloadAll(); })
          .catch(function (err) { toast(err.message); });
        return;
      }
      if (target.hasAttribute('data-setup-choice')) {
        state.setup.choice = target.getAttribute('data-setup-choice');
        if (state.setup.choice !== 'sole') state.setup.selected.clear();
        renderSetup();
        return;
      }
      if (target.hasAttribute('data-setup-source')) {
        var sid = target.getAttribute('data-setup-source');
        if (target.checked) state.setup.selected.add(sid); else state.setup.selected.delete(sid);
        var submit = document.getElementById('setup-submit');
        if (submit) submit.disabled = !(state.setup.choice === 'sole' && state.setup.selected.size > 0);
        return;
      }
      if (target.hasAttribute('data-preset')) {
        var p = target.getAttribute('data-preset');
        var end = latestLocalDate();
        var earliest = earliestLocalDate() || end;
        if (p === '14d') { state.rangeEnd = end; state.rangeStart = addDays(end, -13); if (earliest > state.rangeStart) state.rangeStart = earliest; }
        if (p === '28d') { state.rangeEnd = end; state.rangeStart = addDays(end, -27); if (earliest > state.rangeStart) state.rangeStart = earliest; }
        if (p === 'all') { state.rangeEnd = end; state.rangeStart = earliest; }
        state.rangeTouched = true;
        state.selected = null; state.binDetails = null;
        loadView().catch(function (err) { toast(err.message); });
        return;
      }
      if (target.hasAttribute('data-bin')) {
        state.binMin = Number(target.getAttribute('data-bin'));
        state.selected = null; state.binDetails = null;
        loadView().catch(function (err) { toast(err.message); });
        return;
      }
      if (target.hasAttribute('data-mode')) {
        state.doublePlot = target.getAttribute('data-mode') === '48';
        renderToolbar(); renderGrid(); renderInspector();
        return;
      }
      if (target.hasAttribute('data-source-toggle')) {
        var toggleId = target.getAttribute('data-source-toggle');
        if (state.visible.has(toggleId)) {
          if (state.visible.size === 1) { toast('At least one source lane stays visible. Enable another source first.'); return; }
          state.visible.delete(toggleId);
        } else state.visible.add(toggleId);
        renderAll();
        return;
      }
      if (target.id === 'lan-enable') {
        var hostEl = document.getElementById('lan-host');
        var chosenHost = hostEl ? hostEl.value : null;
        api('/api/lan/enable', { method: 'POST', body: JSON.stringify({ host: chosenHost, ttl_seconds: 1800 }) })
          .then(function (status) {
            state.invite = null;
            toast('Local-network sharing enabled on ' + status.base_url + ' for this session; encrypted transport only. No firewall rule was changed.');
            return reloadAll().then(function () { if (els['invite-dialog'].open) renderInvite(); });
          })
          .catch(function (err) { toast(err.message); });
        return;
      }
      if (target.id === 'lan-disable') {
        api('/api/lan/disable', { method: 'POST', body: '{}' })
          .then(function () {
            state.invite = null;
            toast('Local-network sharing stopped; the LAN listener is closed and loopback-only mode is restored.');
            return reloadAll().then(function () { if (els['invite-dialog'].open) renderInvite(); });
          })
          .catch(function (err) { toast(err.message); });
        return;
      }
      if (target.id === 'pair-create') {
        api('/api/pair/invite', { method: 'POST', body: '{}' })
          .then(function (invite) { state.invite = invite; renderInvite(); toast('Local invite created; code is single-use and expires in 5 minutes. It is not logged.'); })
          .catch(function (err) { toast(err.message); });
        return;
      }
      if (target.id === 'pair-join') {
        var inviterUrl = (document.getElementById('pair-url') || {}).value || '';
        var inviteCode = (document.getElementById('pair-code') || {}).value || '';
        api('/api/pair/join', { method: 'POST', body: JSON.stringify({ inviter_url: inviterUrl.trim(), code: inviteCode.trim() }) })
          .then(function (result) {
            state.invite = null;
            var sync = result.sync && result.sync.results && result.sync.results[0];
            toast('Pairing complete' + (sync ? ': sync ' + sync.status + ', imported ' + (sync.imported || 0) : '') + '.');
            return reloadAll().then(function () { if (els['invite-dialog'].open) renderInvite(); });
          })
          .catch(function (err) { toast(err.message); });
        return;
      }
      if (target.hasAttribute('data-sync-now')) {
        var pairId = target.getAttribute('data-sync-now');
        api('/api/sync/now', { method: 'POST', body: JSON.stringify({ pair_id: pairId }) })
          .then(function (result) {
            var item = (result.results || [])[0];
            toast(item ? ('Sync with ' + item.peer_label + ': ' + item.status + (item.status === 'ok' ? ', imported ' + (item.imported || 0) : '') + '.') : 'No paired device to sync.');
            return reloadAll().then(function () { if (els['invite-dialog'].open) renderInvite(); });
          })
          .catch(function (err) { toast(err.message); });
        return;
      }
      if (target.hasAttribute('data-live-config')) {
        var liveId = target.getAttribute('data-live-config');
        var selectEl = document.getElementById('live-cad-' + liveId);
        var cadence = selectEl ? Number(selectEl.value) : 15;
        api('/api/live/config', { method: 'POST', body: JSON.stringify({ source_id: liveId, cadence_seconds: cadence, window_seconds: cadence }) })
          .then(function () { toast('Live poll cadence saved: ' + cadence + ' s ticks, ' + cadence + ' s input-recency window.'); return reloadAll(); })
          .catch(function (err) { toast(err.message); });
        return;
      }
      if (target.hasAttribute('data-live-sample')) {
        var sampleId = target.getAttribute('data-live-sample');
        api('/api/live/tick', { method: 'POST', body: JSON.stringify({ force: true }) })
          .then(function (result) {
            var item = (result.results || []).filter(function (r) { return r.source_id === sampleId; })[0];
            if (item && (item.status === 'appended' || item.status === 'extended')) toast('Live tick recorded: ' + item.state + ' (' + item.status + ').');
            else if (item) toast('Live tick not recorded: ' + (item.reason || item.status || 'unavailable') + '.');
            return reloadAll();
          })
          .catch(function (err) { toast(err.message); });
        return;
      }
      if (target.hasAttribute('data-consent-source')) {
        var csid = target.getAttribute('data-consent-source');
        var caction = target.getAttribute('data-consent-action');
        api('/api/consent', { method: 'POST', body: JSON.stringify({ source_id: csid, action: caction }) })
          .then(function () { toast('Collection ' + (caction === 'pause' ? 'paused' : caction === 'stop' ? 'stopped' : 'resumed') + '; stored history is unchanged.'); return reloadAll(); })
          .catch(function (err) { toast(err.message); });
        return;
      }
      if (target.id === 'download-svg') { downloadSvgGraph(); return; }
      if (target.id === 'download-png') { downloadPngGraph(); return; }
      if (target.id === 'download-json') { downloadExport('json'); return; }
      if (target.id === 'download-csv') { downloadExport('csv'); return; }
      var cell = target.closest('.cell[data-key]');
      if (cell) { selectCell(cell); }
    });
    document.addEventListener('change', function (e) {
      if (e.target.id === 'range-start') {
        state.rangeStart = e.target.value; state.rangeTouched = true;
        if (state.rangeStart && state.rangeEnd && state.rangeStart > state.rangeEnd) state.rangeEnd = state.rangeStart;
        state.selected = null; state.binDetails = null;
        loadView().catch(function (err) { toast(err.message); });
      }
      if (e.target.id === 'range-end') {
        state.rangeEnd = e.target.value; state.rangeTouched = true;
        if (state.rangeStart && state.rangeEnd && state.rangeEnd < state.rangeStart) state.rangeStart = state.rangeEnd;
        state.selected = null; state.binDetails = null;
        loadView().catch(function (err) { toast(err.message); });
      }
      if (e.target.hasAttribute && e.target.hasAttribute('data-setup-source')) {
        var sid = e.target.getAttribute('data-setup-source');
        if (e.target.checked) state.setup.selected.add(sid); else state.setup.selected.delete(sid);
        var submit = document.getElementById('setup-submit');
        if (submit) submit.disabled = !(state.setup.choice === 'sole' && state.setup.selected.size > 0);
      }
    });
    if (els.rows) {
      els.rows.addEventListener('keydown', function (e) {
        var cell = e.target.closest ? e.target.closest('.cell[data-key]') : null;
        if (!cell) return;
        var keys = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
        if (!keys[e.key]) return;
        e.preventDefault();
        var row = Number(cell.getAttribute('data-row-idx'));
        var col = Number(cell.getAttribute('data-col-idx'));
        var nextRow = row + keys[e.key][1];
        var nextCol = col + keys[e.key][0];
        var next = els.rows.querySelector('.cell[data-row-idx="' + nextRow + '"][data-col-idx="' + nextCol + '"]:not(:disabled)');
        if (next) { next.focus(); selectCell(next); }
      });
    }
  }

  bindEvents();
  reloadAll().catch(function (err) { toast('Unable to load local store: ' + err.message); });
})();
