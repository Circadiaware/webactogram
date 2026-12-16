/* WebActogram digital actogram - production local client for the R1a personal instrument. */
(function () {
  'use strict';

  var TOKEN = document.querySelector('meta[name="wa-token"]').content;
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
    var node = document.createElement('div');
    node.className = 'toast';
    node.textContent = message;
    els['toast-region'].appendChild(node);
    setTimeout(function () { if (node.parentNode) node.parentNode.removeChild(node); }, 4800);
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
      renderAll();
    });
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
    els['topbar-status'].innerHTML = pills.join('');
  }

  function renderBanner() {
    var enabled = state.api.sources.filter(function (s) { return s.consent === 'enabled'; }).length;
    if (!enabled) {
      els['onboarding-banner'].innerHTML = '<div><strong>First use</strong>Nothing is collected until you opt in. WebActogram is only for one person&rsquo;s personal, sole-user devices and profiles; shared or family device activity cannot be attributed here.</div><div class="banner-actions"><button type="button" class="btn small accent" data-setup-open>First-use setup</button></div>';
    } else {
      els['onboarding-banner'].innerHTML = '<div><strong>Opted in</strong>Collection is enabled for ' + enabled + ' source' + (enabled === 1 ? '' : 's') + '. This build reads only retrospective timestamp-only browser history; live polling, pairing and mobile adapters are not yet included and are not simulated.</div><div class="banner-actions"><button type="button" class="btn small ghost" data-setup-open>Review setup</button></div>';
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
    items.push('<span class="legend-item"><span class="sw sw-proxy" aria-hidden="true"></span><strong>Indirect history</strong> timestamp in bin</span>');
    items.push('<span class="legend-item"><span class="sw sw-missing" aria-hidden="true"></span><strong>Unavailable</strong> no timestamp; never quiet or zero</span>');
    items.push('<span class="legend-item"><span class="chip ghost">Direct input, monitored quiet, live tape: not in this browser-only slice</span></span>');
    els['legend'].innerHTML = items.join('');
  }

  function cellStateFor(count) {
    return count > 0 ? 'proxy' : 'missing';
  }
  function laneWords(count) {
    return count > 0 ? ('indirect history, ' + count + ' timestamp' + (count === 1 ? '' : 's')) : 'unavailable, no timestamp recorded';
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
    els['plot-extra'].innerHTML = '<span class="plot-badge ochre">Retrospective browser timestamps only</span>';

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
          var counts = actualDay.counts[s.source_id] || [];
          var count = counts[localBin] || 0;
          var st = cellStateFor(count);
          lanes += '<span class="lane st-' + st + ' lane-role-' + sourceRole(s.source_id) + (vis.length === 1 ? ' solo-lane' : '') + '"></span>';
          ariaParts.push(s.label + ' ' + laneWords(count));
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
      if (!d.sources.length) {
        sourceRows = '<div class="insp-row missing-row"><span class="insp-mark"></span><div><div class="insp-src">Unavailable <small>no timestamp in bin</small></div><div class="insp-detail"><b>No observation was recorded in this bin.</b> Absence of timestamp is unavailable, not monitored quiet and not zero usage.</div></div><span class="chip ghost">Unavailable</span></div>';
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
    }
    els['inspector'].innerHTML = '<div class="panel-head"><div><div class="panel-kicker">Bin inspector &middot; display clock ' + esc(offsetLabelFromMinutes(state.offset)) + '</div><h2 class="panel-title">' + esc(dateInfo(sel.date).long) + '</h2></div><span class="chip ochre">' + esc(clockLabel(sel.binIndex * sel.binMinutes)) + '&ndash;' + esc(clockLabel((sel.binIndex + 1) * sel.binMinutes)) + '</span></div>' +
      (d ? '<div class="insp-clock"><span>' + esc(d.utc_start) + ' to ' + esc(d.utc_end) + ' UTC</span><span class="utc">&middot; display bin ' + esc(sel.binMinutes) + ' min</span></div>' : '<div class="insp-clock">Loading timestamps...</div>') +
      '<div class="insp-rule"></div>' + (d ? sourceRows : '') +
      '<div class="inspector-foot warn"><span>Observed offsets are stored only when supplied by a source. This browser adapter converts epoch timestamps to UTC, so the observed offset remains unknown and the display clock is labeled as a view setting.</span></div>';
  }

  function renderLinkPanel() {
    var sources = state.api.sources;
    var rows = '';
    if (!sources.length) {
      rows = '<div class="link-empty"><p>No supported browser history files were found in the standard locations for this platform. Nothing has been read. Mobile and live OS adapters arrive in later increments.</p></div>';
    } else {
      rows = '<div class="device-list">' + sources.map(function (s) {
        var action = '';
        if (s.consent === 'off') action = '<button type="button" class="btn accent small" data-setup-open>Opt in</button>';
        if (s.consent === 'paused') action = '<button type="button" class="rec-toggle" data-consent-source="' + esc(s.source_id) + '" data-consent-action="enable"><span class="rec-ico"></span>Resume</button><button type="button" class="btn ghost small" data-consent-source="' + esc(s.source_id) + '" data-consent-action="stop">Stop</button>';
        if (s.consent === 'enabled') action = '<button type="button" class="rec-toggle" data-consent-source="' + esc(s.source_id) + '" data-consent-action="pause"><span class="rec-ico"></span>Pause</button><button type="button" class="btn ghost small" data-consent-source="' + esc(s.source_id) + '" data-consent-action="stop">Stop</button>';
        var first = s.first_observation_utc_us != null ? dateFromUtcUs(s.first_observation_utc_us, state.offset) : 'none';
        var last = s.last_observation_utc_us != null ? dateFromUtcUs(s.last_observation_utc_us, state.offset) : 'none';
        return '<div class="device-row"><span class="device-dot ' + (sourceRole(s.source_id) % 2 === 0 ? 'teal' : 'coral') + '"></span>' +
          '<div><div class="device-name">' + esc(s.label) + '<small>' + esc(s.family) + ' &middot; ' + esc(s.evidence_kind) + '</small></div>' +
          '<div class="device-sub">' + esc(s.observation_count) + ' timestamps stored &middot; earliest ' + esc(first) + ' &middot; latest ' + esc(last) + '<br>Status: ' + esc(STATUS_LABEL[s.status] || s.status) + (s.last_acquired_utc_us ? ' &middot; last refresh ' + esc(new Date(Math.floor(s.last_acquired_utc_us / 1000)).toISOString().replace('T', ' ').slice(0, 19)) + ' UTC' : '') + '</div>' +
          '<div class="source-capability">' + esc(s.capability_note) + '</div></div>' +
          '<div class="device-actions"><span class="source-consent ' + esc(s.consent) + '">' + esc(CONSENT_LABEL[s.consent] || s.consent) + '</span>' + action + '</div></div>';
      }).join('') + '</div>';
    }
    els['link-panel'].innerHTML = '<div class="panel-head"><div><div class="panel-kicker">Record &amp; sources</div><h2 class="panel-title">One person&rsquo;s timestamp-only record</h2></div><button type="button" class="btn ghost small" id="panel-refresh">Refresh enabled</button></div>' +
      rows +
      '<div class="inspector-foot"><span>Sole-user scope: shared or family device profiles are not attributable to one person here. Pausing or stopping collection never deletes stored timestamps. Stop means no further reads until you opt in again.</span></div>';
  }

  function renderTapePanel() {
    var sources = state.api.sources;
    var rows = sources.length ? sources.map(function (s) {
      var first = s.first_observation_utc_us != null ? new Date(Math.floor(s.first_observation_utc_us / 1000)).toISOString().replace('.000Z', 'Z') : 'none';
      var last = s.last_observation_utc_us != null ? new Date(Math.floor(s.last_observation_utc_us / 1000)).toISOString().replace('.000Z', 'Z') : 'none';
      return '<div class="tape-summary-row"><div><strong>' + esc(s.label) + '</strong> <span class="meta">' + esc(s.family) + ' &middot; ' + esc(s.evidence_kind) + ' &middot; irregular historical events (no polling cadence)</span></div>' +
        '<div class="meta">earliest ' + esc(first) + ' &middot; latest ' + esc(last) + ' &middot; ' + esc(s.observation_count) + ' stored &middot; ' + esc(CONSENT_LABEL[s.consent] || s.consent) + '</div></div>';
    }).join('') : '<p class="panel-note">No sources discovered yet. The timestamp tape populates only from real store records.</p>';
    els['tape-panel'].innerHTML = '<div class="tape-head"><div><div class="panel-kicker">Coverage &amp; acquisition record</div><h2 class="panel-title">Timestamp-only source coverage</h2></div><span class="chip ghost">No simulated polls</span></div>' +
      '<p class="panel-note">Retrospective browser timestamps have no polling cadence and do not cover quiet periods. Per-poll live tape appears only when a real live adapter is implemented; absent periods stay unavailable.</p>' +
      '<div class="tape-rows">' + rows + '</div>' +
      '<div class="tape-fields"><strong>Allowlisted fields:</strong><span class="field-chips">' +
      ['device_id', 'source_id', 'evidence_kind', 'timestamp_utc_us', 'observed_offset_minutes', 'cadence_seconds', 'acquired_utc_us'].map(function (f) { return '<span class="field-chip">' + esc(f) + '</span>'; }).join('') +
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
      '<p class="setup-p">Confirm the scope of the devices and browser profiles you want to include. Collection stays off until you explicitly enable a source, and you can pause or stop at any time without deleting stored timestamps.</p>' +
      '<div class="choice-cards"><button type="button" class="choice-card" data-setup-choice="sole" aria-pressed="' + (sole ? 'true' : 'false') + '"><strong><span class="radio"></span>My personal sole-user devices</strong><span>I am the only person using these devices and profiles; their activity can be attributed to me.</span></button>' +
      '<button type="button" class="choice-card" data-setup-choice="shared" aria-pressed="' + (shared ? 'true' : 'false') + '"><strong><span class="radio"></span>Shared or family device</strong><span>More than one person uses this device or profile; activity cannot be attributed to one person.</span></button></div>' +
      (shared ? '<div class="setup-refusal"><strong>Collection refused for shared or family devices.</strong> Pooling their activity under one person would fabricate attribution and violate the privacy boundary. No source will be enabled from this choice.</div>' : '') +
      (sole ? '<h3 class="setup-h2">Choose sources to enable</h3><p class="setup-p">Each selected source is read with a narrow, read-only timestamp query. No URL, title, page text, application identity, key value or cursor position is selected, stored, logged or exported.</p><div class="setup-source-list">' + sourceRows + '</div>' +
        '<div class="setup-capability"><h4>Included in this build</h4><p>Retrospective browser history formats on Windows, macOS and Linux: Chromium-family profiles (Chrome, Edge, Brave, Chromium), Firefox and Safari. Only timestamps and the allowlisted provenance fields cross the boundary. Views and exports never limit or delete stored history.</p></div>' +
        '<div class="setup-capability"><h4>Not included yet &mdash; shown honestly, not simulated</h4><p>Live OS/browser polling and sampling tape, Windows/Linux capability adapters, Android Usage Access and iOS report-extension adapters, and pairing/sync are later milestones. No placeholder input generator, fake QR code or inert short code is shipped.</p></div>' : '') +
      '</div><div class="modal-foot"><div class="note">WebActogram is not a medical device and does not diagnose, score or validate sleep. Missing browser periods are unavailable, not quiet.</div><div class="right"><button type="button" class="btn ghost" data-close-dialog>Cancel</button><button type="button" class="btn accent" id="setup-submit"' + (canSubmit ? '' : ' disabled') + '>Enable selected sources</button></div></div></div>';
  }

  function renderInvite() {
    els['invite-dialog'].innerHTML = '<div class="modal-frame"><div class="modal-head"><div><div class="modal-kicker">Pairing &middot; planned capability</div><h2 class="modal-title">Invite device</h2><p class="modal-sub">Pairing and multi-device reconciliation are not included in this build. No QR code, short code or sharing endpoint is generated here.</p></div><button type="button" class="modal-close" data-close-dialog aria-label="Close pairing">&times;</button></div>' +
      '<div class="modal-body"><div class="pair-grid"><div class="pair-col host"><div class="pair-col-kicker"><span class="step-no">Current build</span><span class="chip ghost">Offline local only</span></div><h3>What works now</h3><p>This page reads only from its own loopback server and local SQLite store. Nothing leaves the device. You can inspect, refresh and export all stored timestamps locally.</p></div>' +
      '<div class="pair-col peer"><div class="pair-col-kicker"><span class="step-no">Later increment</span><span class="chip ochre">Not yet implemented</span></div><h3>Planned explicit opt-in pairing</h3><p>QR and URL plus short code invitations from either direction, safe concurrent sync, offline deduplication and per-device provenance are queued after the store/adapter contract and isolated two-instance tests exist. This build intentionally shows no inert pairing controls.</p></div></div></div>' +
      '<div class="modal-foot"><div class="note">Consent to pair will be explicit opt-in to ongoing reconciliation; both editions keep local access and the graph.</div><div class="right"><button type="button" class="btn primary" data-close-dialog>Close</button></div></div></div>';
  }

  function renderExport() {
    var h = state.api.history;
    var fields = ['device_id', 'source_id', 'evidence_kind', 'timestamp_utc', 'timestamp_utc_us', 'observed_offset_minutes', 'cadence_seconds', 'acquired_utc_us'];
    els['export-dialog'].innerHTML = '<div class="modal-frame"><div class="modal-head"><div><div class="modal-kicker">Local export &middot; full history</div><h2 class="modal-title">Export stored observations</h2><p class="modal-sub">Exports always include every stored observation regardless of the current date view. Fields are allowlisted: no titles, URLs, page or media content, application names, keys, cursor positions or profile paths can appear.</p></div><button type="button" class="modal-close" data-close-dialog aria-label="Close export">&times;</button></div>' +
      '<div class="modal-body"><p class="panel-note">Stored observations: <strong>' + esc(h.observation_count) + '</strong>. Observations in the current view: <strong>' + esc(state.view ? state.view.view_observation_count : 0) + '</strong>. Exported record count: <strong>' + esc(h.observation_count) + '</strong> (full store).</p>' +
      '<div class="export-fields">' + fields.map(function (f) { return '<span class="field-chip">' + esc(f) + '</span>'; }).join('') + '</div>' +
      '<p class="panel-note">Missing observed offsets are exported as null (empty in CSV), never filled from the display clock. Timestamps are UTC; provenance identifies the pseudonymous local device and logical source.</p>' +
      '<div class="export-actions"><button type="button" class="btn accent" id="download-json">Download JSON</button><button type="button" class="btn primary" id="download-csv">Download CSV</button></div></div>' +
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
        Promise.all(ids.map(function (id) { return api('/api/consent', { method: 'POST', body: JSON.stringify({ source_id: id, action: 'enable' }) }); }))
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
      if (target.hasAttribute('data-consent-source')) {
        var csid = target.getAttribute('data-consent-source');
        var caction = target.getAttribute('data-consent-action');
        api('/api/consent', { method: 'POST', body: JSON.stringify({ source_id: csid, action: caction }) })
          .then(function () { toast('Collection ' + (caction === 'pause' ? 'paused' : caction === 'stop' ? 'stopped' : 'resumed') + '; stored history is unchanged.'); return reloadAll(); })
          .catch(function (err) { toast(err.message); });
        return;
      }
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
