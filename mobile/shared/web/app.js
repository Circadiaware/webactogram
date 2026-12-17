/* WebActogram native mobile client (Android WebView / iOS WKWebView) - offline timestamp-only UI over a versioned native bridge. */
(function () {
  'use strict';

  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  var DOW = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  var DOW_LONG = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  var OFFSET_MIN = -new Date().getTimezoneOffset();
  var COLORS = ['#0C6B63', '#CE522B', '#9A6A12', '#5E6A6D'];
  var CONSENT_LABEL = { off: 'not opted in', enabled: 'enabled', paused: 'paused', synced: 'synced' };
  var STATUS_LABEL = {
    not_collected: 'not collected yet', ok: 'last query ok', usage_access_required: 'Usage Access not granted',
    access_denied: 'access denied', unsupported: 'unsupported Android version', source_error: 'query error',
    consent_required: 'not opted in', config_required: 'not configured'
  };
  var els = {};
  ['topbar-status', 'onboarding-banner', 'atlas-subtitle', 'atlas-summary', 'range-presets', 'range-start',
    'range-end', 'bin-controls', 'plot-mode', 'source-filter', 'legend', 'plot-caption', 'plot-extra',
    'grid-scroll', 'inner', 'ruler', 'rows', 'inspector', 'link-panel', 'tape-panel', 'setup-dialog',
    'pairing-dialog', 'export-dialog', 'toast-region'].forEach(function (id) { els[id] = document.getElementById(id); });
  document.body.className = 'mobile-build';

  var state = {
    api: null,
    observations: [],
    offset: OFFSET_MIN,
    binMin: 30,
    doublePlot: false,
    rangeStart: null,
    rangeEnd: null,
    rangeTouched: false,
    visible: new Set(),
    knownSources: new Set(),
    selected: null,
    setup: { choice: null, selected: new Set() },
    pairing: { invite: null, deadline: 0, expiresUs: null, expiring: false, timer: null }
  };

  function esc(value) {
    return String(value == null ? '' : value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function xmlEscape(value) { return esc(value); }
  function parseMaybeJson(value) {
    if (typeof value !== 'string') return value;
    try { return JSON.parse(value); } catch (err) { return value; }
  }
  function bridgeRaw(name) {
    var args = Array.prototype.slice.call(arguments, 1);
    if (!window.WebActogramNative || typeof window.WebActogramNative[name] !== 'function') {
      return Promise.reject(new Error('Native bridge method unavailable: ' + name));
    }
    try {
      return Promise.resolve(window.WebActogramNative[name].apply(window.WebActogramNative, args)).then(function (value) {
        if (value && typeof value === 'object' && value.__wa_error) throw new Error(value.__wa_error);
        return value;
      });
    } catch (err) { return Promise.reject(err); }
  }
  function bridge(name) {
    var args = Array.prototype.slice.call(arguments, 1);
    return bridgeRaw.apply(null, [name].concat(args)).then(parseMaybeJson).then(function (value) {
      if (value && typeof value === 'object' && value.__wa_error) throw new Error(value.__wa_error);
      return value;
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
    close.type = 'button'; close.className = 'toast-close'; close.setAttribute('aria-label', 'Dismiss message'); close.textContent = '\u00d7';
    close.addEventListener('click', function () { if (node.parentNode) node.parentNode.removeChild(node); });
    node.appendChild(text); node.appendChild(close); region.appendChild(node);
    setTimeout(function () { if (node.parentNode) node.parentNode.removeChild(node); }, 5200);
  }
  function sourceById(id) {
    var list = state.api ? state.api.sources : [];
    for (var i = 0; i < list.length; i++) if (list[i].source_id === id) return list[i];
    return null;
  }
  function sourceRole(id) {
    var list = state.api ? state.api.sources : [];
    for (var i = 0; i < list.length; i++) if (list[i].source_id === id) return i % 4;
    return 0;
  }
  function visibleSources() { return (state.api ? state.api.sources : []).filter(function (s) { return state.visible.has(s.source_id); }); }
  function dateFromMs(ms, offsetMin) { return new Date(Math.floor(ms + offsetMin * 60000)).toISOString().slice(0, 10); }
  function addDays(dateStr, days) { var d = new Date(dateStr + 'T00:00:00Z'); d.setUTCDate(d.getUTCDate() + days); return d.toISOString().slice(0, 10); }
  function minDate(a, b) { return a < b ? a : b; }
  function latestLocalDate() {
    var h = state.api && state.api.history;
    if (h && h.last_timestamp_utc_ms != null) return dateFromMs(h.last_timestamp_utc_ms, state.offset);
    return dateFromMs(Date.now(), state.offset);
  }
  function earliestLocalDate() {
    var h = state.api && state.api.history;
    if (h && h.first_timestamp_utc_ms != null) return dateFromMs(h.first_timestamp_utc_ms, state.offset);
    return null;
  }
  function applyDefaultRange() {
    var end = latestLocalDate();
    var earliest = earliestLocalDate();
    var start = addDays(end, -27);
    if (earliest && earliest > start) start = earliest;
    if (start > end) start = end;
    state.rangeStart = start; state.rangeEnd = end;
  }
  function offsetLabel(offset) { var s = offset >= 0 ? '+' : '-'; var a = Math.abs(offset); return 'UTC' + s + String(Math.floor(a / 60)).padStart(2, '0') + ':' + String(a % 60).padStart(2, '0'); }
  function clockLabel(minutes) { var m = ((minutes % 1440) + 1440) % 1440; return String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0'); }
  function dateInfo(dateStr) {
    var d = new Date(dateStr + 'T00:00:00Z');
    return { dow: DOW[d.getUTCDay()], dd: String(d.getUTCDate()).padStart(2, '0'), mon: MONTHS[d.getUTCMonth()], long: DOW_LONG[d.getUTCDay()] + ' ' + d.getUTCDate() + ' ' + MONTHS[d.getUTCMonth()] + ' ' + d.getUTCFullYear() };
  }
  function isoUtc(ms) { return new Date(ms).toISOString().replace('.000Z', 'Z'); }

  function loadState() {
    return bridge('getState').then(function (data) {
      state.api = data;
      var ids = (data.sources || []).map(function (s) { return s.source_id; });
      ids.forEach(function (id) { if (!state.knownSources.has(id)) { state.knownSources.add(id); state.visible.add(id); } });
      if (!state.rangeStart || !state.rangeTouched) applyDefaultRange();
    });
  }

  function loadData() {
    var startDay = Math.floor(Date.parse(state.rangeStart + 'T00:00:00Z') / 86400000);
    var endDay = Math.floor(Date.parse(state.rangeEnd + 'T00:00:00Z') / 86400000);
    var startUtc = startDay * 86400000 - state.offset * 60000;
    var endUtc = (endDay + 1) * 86400000 - state.offset * 60000;
    return bridge('getObservationsBetween', String(startUtc), String(endUtc)).then(function (rows) {
      state.observations = Array.isArray(rows) ? rows : [];
      renderAll();
    });
  }

  function reloadAll() {
    return loadState().then(loadData).catch(function (err) { toast(err && err.message ? err.message : String(err)); });
  }

  function binStateFor(day, sourceId, localBin) {
    var counts = day.counts[sourceId] || { indirect_history: [], direct_input: [] };
    var indirect = counts.indirect_history[localBin] || 0;
    var direct = counts.direct_input[localBin] || 0;
    if (indirect > 0) return { state: 'proxy', count: indirect, kind: 'indirect_history' };
    if (direct > 0) return { state: 'input', count: direct, kind: 'direct_input' };
    return { state: 'missing', count: 0, kind: 'unavailable' };
  }
  function laneWords(info) {
    if (info.state === 'proxy') return 'indirect history, ' + info.count + ' timestamp' + (info.count === 1 ? '' : 's');
    if (info.state === 'input') return 'explicit in-app timestamp, ' + info.count + ' timestamp' + (info.count === 1 ? '' : 's');
    return 'unavailable, no timestamp recorded';
  }

  function buildView() {
    var startDay = Math.floor(Date.parse(state.rangeStart + 'T00:00:00Z') / 86400000);
    var endDay = Math.floor(Date.parse(state.rangeEnd + 'T00:00:00Z') / 86400000);
    var binsPerDay = 1440 / state.binMin;
    var binMs = 86400000 / binsPerDay;
    var dayMap = {};
    var days = [];
    for (var d = startDay; d <= endDay; d++) {
      var dateStr = new Date(d * 86400000).toISOString().slice(0, 10);
      var counts = {};
      (state.api.sources || []).forEach(function (s) { counts[s.source_id] = { indirect_history: new Array(binsPerDay).fill(0), direct_input: new Array(binsPerDay).fill(0) }; });
      var day = { dayIndex: d, date: dateStr, counts: counts, occupied: new Array(binsPerDay).fill(0), raw: [] };
      dayMap[d] = day; days.push(day);
    }
    state.observations.forEach(function (obs) {
      var localMs = obs.timestamp_utc_ms + state.offset * 60000;
      var dayIndex = Math.floor(localMs / 86400000);
      var day = dayMap[dayIndex];
      if (!day) return;
      var idx = Math.floor((localMs - dayIndex * 86400000) / binMs);
      if (idx < 0 || idx >= binsPerDay) return;
      var sourceCounts = day.counts[obs.source_id];
      if (!sourceCounts) sourceCounts = day.counts[obs.source_id] = { indirect_history: new Array(binsPerDay).fill(0), direct_input: new Array(binsPerDay).fill(0) };
      var kind = obs.evidence_kind === 'direct_input' ? 'direct_input' : 'indirect_history';
      sourceCounts[kind][idx] += 1;
      day.occupied[idx] = 1;
      day.raw.push({ obs: obs, bin: idx });
    });
    return { days: days, binsPerDay: binsPerDay, byDay: dayMap };
  }

  function renderAll() {
    if (!state.api) return;
    var view = buildView();
    state.view = view;
    renderTopbar();
    renderBanner();
    renderAtlas(view);
    renderToolbar();
    renderLegend();
    renderGrid(view);
    renderInspector(view);
    renderLinkPanel();
    renderTapePanel();
    if (els['pairing-dialog'] && els['pairing-dialog'].open) renderPairing();
  }

  function renderTopbar() {
    var h = state.api.history || {};
    var enabled = (state.api.sources || []).filter(function (s) { return s.consent === 'enabled'; }).length;
    var platform = state.api.platform === 'android' ? 'Android' : (state.api.platform === 'ios' ? 'iOS' : 'Mobile');
    var pills = [
      '<span class="status-pill"><span class="dot"></span>Offline native store</span>',
      '<span class="status-pill"><span class="dot"></span>' + esc(h.observation_count || 0) + ' timestamps retained</span>',
      '<span class="status-pill ' + (enabled ? '' : 'off') + '"><span class="dot"></span>' + enabled + ' source' + (enabled === 1 ? '' : 's') + ' enabled</span>',
      '<span class="status-pill off"><span class="dot"></span>' + esc(platform) + ' &middot; ' + esc(state.api.edition || 'personal') + ' build</span>'
    ];
    var lan = state.api.lan_share || {};
    var pairs = state.api.pairs || [];
    if (lan.active) pills.push('<span class="status-pill warn"><span class="dot"></span>LAN sharing active</span>');
    if (pairs.length) pills.push('<span class="status-pill"><span class="dot"></span>' + pairs.length + ' paired device' + (pairs.length === 1 ? '' : 's') + '</span>');
    els['topbar-status'].innerHTML = pills.join('');
  }

  function renderBanner() {
    var attested = state.api.attestation && state.api.attestation.attested;
    var enabled = (state.api.sources || []).filter(function (s) { return s.consent === 'enabled'; }).length;
    if (!enabled && attested) {
      els['onboarding-banner'].innerHTML = '<div><strong>Sole-user attestation recorded</strong>No source is enabled. Stored timestamps remain intact; enable a source deliberately to collect again.</div><div class="banner-actions"><button type="button" class="btn small accent" data-setup-open>Review setup</button></div>';
    } else if (!enabled) {
      els['onboarding-banner'].innerHTML = '<div><strong>First use</strong>Nothing is collected until you opt in. WebActogram is for one person&rsquo;s personal, sole-user device only; shared or family device activity cannot be attributed here.</div><div class="banner-actions"><button type="button" class="btn small accent" data-setup-open>First-use setup</button></div>';
    } else {
      var enabledNote = state.api.platform === 'ios'
        ? 'This iOS client records only explicit foreground in-app timestamps; no device-wide history, background collection or monitored quiet is produced.'
        : 'Usage Access provides sparse indirect history only on refresh; no background polling or monitored quiet is produced on this client.';
      els['onboarding-banner'].innerHTML = '<div><strong>Opted in</strong>Collection is enabled for ' + enabled + ' source' + (enabled === 1 ? '' : 's') + '. ' + enabledNote + '</div><div class="banner-actions"><button type="button" class="btn small ghost" data-setup-open>Review setup</button></div>';
    }
  }

  function renderAtlas(view) {
    var h = state.api.history || {};
    var first = h.first_timestamp_utc_ms != null ? dateFromMs(h.first_timestamp_utc_ms, state.offset) : null;
    var last = h.last_timestamp_utc_ms != null ? dateFromMs(h.last_timestamp_utc_ms, state.offset) : null;
    els['atlas-subtitle'].textContent = (first && last)
      ? 'On-device timestamp-only record. Stored display dates: ' + first + ' to ' + last + '. Views are derived and never truncate stored observations.'
      : 'On-device timestamp-only record. No timestamps are stored yet; enable a personal source and Refresh.';
    var occupied = 0;
    view.days.forEach(function (day) { occupied += day.occupied.reduce(function (a, b) { return a + b; }, 0); });
    els['atlas-summary'].innerHTML = '<div class="readout-main"><strong>' + esc(h.observation_count || 0) + '</strong> timestamps retained</div>' +
      '<div class="readout-sub">' + occupied + ' occupied bins in view &middot; ' + view.days.length + ' days &middot; ' + state.binMin + '-min bins<br>' + esc(offsetLabel(state.offset)) + ' display clock (view setting)</div>';
  }

  function renderToolbar() {
    els['range-start'].value = state.rangeStart;
    els['range-end'].value = state.rangeEnd;
    Array.prototype.forEach.call(els['range-presets'].querySelectorAll('button'), function (btn) {
      var p = btn.getAttribute('data-preset'); var pressed = false;
      var latest = latestLocalDate(); var earliest = earliestLocalDate() || latest;
      if (p === '14d') pressed = state.rangeEnd === latest && state.rangeStart === (addDays(latest, -13) < earliest ? earliest : addDays(latest, -13));
      if (p === '28d') pressed = state.rangeEnd === latest && state.rangeStart === (addDays(latest, -27) < earliest ? earliest : addDays(latest, -27));
      if (p === 'all') pressed = state.rangeStart === earliest && state.rangeEnd === latest;
      btn.setAttribute('aria-pressed', pressed ? 'true' : 'false');
    });
    Array.prototype.forEach.call(els['bin-controls'].querySelectorAll('button'), function (btn) { btn.setAttribute('aria-pressed', Number(btn.getAttribute('data-bin')) === state.binMin ? 'true' : 'false'); });
    Array.prototype.forEach.call(els['plot-mode'].querySelectorAll('button'), function (btn) { btn.setAttribute('aria-pressed', (btn.getAttribute('data-mode') === '48') === state.doublePlot ? 'true' : 'false'); });
    els['source-filter'].innerHTML = (state.api.sources || []).map(function (s) {
      return '<button type="button" data-source-toggle="' + esc(s.source_id) + '" aria-pressed="' + (state.visible.has(s.source_id) ? 'true' : 'false') + '"><span class="swatch-dot bg-role-' + sourceRole(s.source_id) + '"></span>' + esc(s.label) + '</button>';
    }).join('') || '<span class="chip ghost">No sources</span>';
  }

  function renderLegend() {
    var items = visibleSources().map(function (s) {
      return '<span class="legend-item"><span class="swatch-dot bg-role-' + sourceRole(s.source_id) + '"></span><strong>' + esc(s.label) + '</strong> lane</span>';
    });
    items.push('<span class="legend-item"><span class="sw sw-proxy"></span><strong>Indirect history</strong> sparse timestamp</span>');
    items.push('<span class="legend-item"><span class="sw sw-pc"></span><strong>Direct timestamp</strong> explicit in-app tap</span>');
    items.push('<span class="legend-item"><span class="sw sw-missing"></span><strong>Unavailable</strong> no evidence; never quiet</span>');
    els['legend'].innerHTML = items.join('');
  }

  function renderGrid(view) {
    var binsPerDay = view.binsPerDay;
    var cols = binsPerDay * (state.doublePlot ? 2 : 1);
    var vis = visibleSources();
    els['inner'].className = 'actogram-inner cols-' + cols;
    var labels = state.doublePlot ? ['00', '06', '12', '18', '24', '30', '36', '42'] : ['00', '03', '06', '09', '12', '15', '18', '21'];
    els['ruler'].innerHTML = labels.map(function (lb, i) { return '<span class="' + (state.doublePlot && i === 4 ? 'wrap-label' : '') + '">' + lb + '</span>'; }).join('') + '<span class="ruler-end">' + (state.doublePlot ? '48' : '24') + '</span>';
    var filterLabel = vis.length ? vis.map(function (s) { return s.label; }).join(', ') : 'no sources visible';
    els['plot-caption'].innerHTML = '<b>' + esc(state.rangeStart) + ' to ' + esc(state.rangeEnd) + '</b><span class="sep">/</span>' + esc(offsetLabel(state.offset)) + ' display<span class="sep">/</span>' + state.binMin + '-min bins<span class="sep">/</span>' + (state.doublePlot ? '48-h double' : '24-h') + '<span class="sep">/</span>' + esc(filterLabel);
    els['plot-extra'].innerHTML = '<span class="plot-badge ochre">' + (state.api.platform === 'android' ? 'Native Android &middot; on-device store' : 'Native iOS &middot; on-device store') + '</span>';
    if (!vis.length) { els['rows'].innerHTML = '<p class="panel-note">No sources are visible.</p>'; return; }
    var latest = latestLocalDate();
    var html = '';
    view.days.forEach(function (day, dayIdx) {
      var dp = dateInfo(day.date);
      html += '<div class="day-row' + (dayIdx > 0 && dayIdx % 7 === 0 ? ' week-start' : '') + (day.date === latest ? ' today-row' : '') + '" data-day="' + esc(day.date) + '">';
      html += '<div class="day-label"><span class="dow">' + dp.dow + '</span><span class="dt">' + dp.dd + '</span><span class="mon">' + dp.mon + '</span></div><div class="row-grid">';
      for (var col = 0; col < cols; col++) {
        var half = col >= binsPerDay ? 1 : 0; var localBin = col % binsPerDay; var actualIdx = dayIdx + half;
        if (actualIdx >= view.days.length) { html += '<button type="button" class="cell out-of-range" disabled tabindex="-1" aria-hidden="true"><span class="lane st-future"></span></button>'; continue; }
        var actualDay = view.days[actualIdx];
        var key = actualDay.date + '|' + localBin;
        var selected = state.selected && state.selected.key === key;
        var cls = 'cell' + (vis.length === 1 ? ' solo' : '') + (selected ? ' selected' : '') + (state.doublePlot && half === 1 && localBin === 0 ? ' wrap-midnight' : '');
        var lanes = ''; var ariaParts = [];
        vis.forEach(function (s) {
          var info = binStateFor(actualDay, s.source_id, localBin);
          lanes += '<span class="lane st-' + info.state + ' lane-role-' + sourceRole(s.source_id) + (vis.length === 1 ? ' solo-lane' : '') + '"></span>';
          ariaParts.push(s.label + ' ' + laneWords(info));
        });
        var startMin = localBin * state.binMin;
        var aria = dp.long + ', ' + clockLabel(startMin) + ' to ' + clockLabel(startMin + state.binMin) + ' on the display clock: ' + ariaParts.join('; ') + '.';
        html += '<button type="button" class="' + cls + '" data-key="' + esc(key) + '" data-date="' + esc(actualDay.date) + '" data-bin-index="' + localBin + '" data-row-idx="' + dayIdx + '" data-col-idx="' + col + '" aria-current="' + (selected ? 'true' : 'false') + '" aria-label="' + esc(aria) + '" title="' + esc(aria) + '">' + lanes + '</button>';
      }
      html += '</div></div>';
    });
    els['rows'].innerHTML = html;
  }

  function renderInspector(view) {
    if (!state.selected) {
      els['inspector'].innerHTML = '<div class="panel-head"><div><div class="panel-kicker">Bin inspector</div><h2 class="panel-title">Select a bin to inspect</h2></div><span class="chip ghost">No bin selected</span></div><p class="panel-note">Choose any cell in the graph to inspect timestamps actually stored for that display bin, the UTC interval and per-source evidence state. Gaps are unavailable, never quiet.</p>';
      return;
    }
    var sel = state.selected; var day = view.byDay[Math.floor(Date.parse(sel.date + 'T00:00:00Z') / 86400000)];
    var rows = '';
    if (day) {
      (state.api.sources || []).forEach(function (s) {
        var entries = day.raw.filter(function (item) { return item.bin === sel.binIndex && item.obs.source_id === s.source_id; });
        if (!entries.length) return;
        var times = entries.sort(function (a, b) { return a.obs.timestamp_utc_ms - b.obs.timestamp_utc_ms; }).map(function (item) {
          var o = item.obs;
          var off = o.observed_offset_minutes == null ? 'unknown' : offsetLabel(o.observed_offset_minutes);
          return new Date(o.timestamp_utc_ms + state.offset * 60000).toISOString().slice(11, 19) + ' display / ' + isoUtc(o.timestamp_utc_ms).slice(11, 19) + ' UTC (observed offset ' + off + ')';
        }).join('; ');
        var kind = entries[0].obs.evidence_kind === 'direct_input' ? 'Explicit in-app timestamp; foreground-only, not device-wide input coverage.' : 'Sparse indirect history proxy; not continuous use, not monitored quiet and not proof of attention.';
        var chip = entries[0].obs.evidence_kind === 'direct_input' ? 'direct' : 'indirect';
        rows += '<div class="insp-row"><span class="insp-mark bg-role-' + sourceRole(s.source_id) + '"></span><div><div class="insp-src">' + esc(s.label) + ' <small>' + esc(entries[0].obs.evidence_kind) + ' &middot; ' + esc(entries[0].obs.device_id) + '</small></div><div class="insp-detail"><b>' + entries.length + ' timestamp' + (entries.length === 1 ? '' : 's') + ' in this bin.</b> ' + kind + '</div><div class="bin-times">' + esc(times) + '</div></div><span class="chip ochre">' + chip + '</span></div>';
      });
      if (!rows) rows = '<div class="insp-row"><span class="insp-mark"></span><div><div class="insp-src">Unavailable <small>no stored timestamp</small></div><div class="insp-detail"><b>No evidence recorded in this bin.</b> Missing evidence is unavailable, not monitored quiet and not zero use.</div></div><span class="chip ghost">Unavailable</span></div>';
    }
    var hourStart = sel.binIndex * state.binMin;
    els['inspector'].innerHTML = '<div class="panel-head"><div><div class="panel-kicker">Bin inspector &middot; display ' + esc(offsetLabel(state.offset)) + '</div><h2 class="panel-title">' + esc(dateInfo(sel.date).long) + '</h2></div><span class="chip ochre">' + clockLabel(hourStart) + '&ndash;' + clockLabel(hourStart + state.binMin) + '</span></div>' +
      '<div class="insp-clock"><span>' + esc(day ? isoUtc(day.dayIndex * 86400000 - state.offset * 60000 + hourStart * 60000) : sel.date) + ' &middot; derived display bin</span></div><div class="insp-rule"></div>' + rows +
      '<div class="inspector-foot warn">Display clock is a view setting. Android UsageEvents provide sparse indirect timestamps; observed offsets are unknown for historical events and stored only for explicit in-app captures. Gaps are never filled.</div>';
  }

  function renderLinkPanel() {
    var sources = state.api.sources || [];
    var usage = state.api.usageAccess || {};
    var rows = sources.length ? sources.map(function (s) {
      var action = '';
      if (s.consent === 'off') action = '<button type="button" class="btn accent small" data-setup-open>Opt in</button>';
      if (s.consent === 'paused') action = '<button type="button" class="rec-toggle" data-consent-source="' + esc(s.source_id) + '" data-consent-action="enable"><span class="rec-ico"></span>Resume</button><button type="button" class="btn ghost small" data-consent-source="' + esc(s.source_id) + '" data-consent-action="stop">Stop</button>';
      if (s.consent === 'enabled') action = '<button type="button" class="rec-toggle" data-consent-source="' + esc(s.source_id) + '" data-consent-action="pause"><span class="rec-ico"></span>Pause</button><button type="button" class="btn ghost small" data-consent-source="' + esc(s.source_id) + '" data-consent-action="stop">Stop</button>';
      var extra = '';
      if (s.source_id === 'android:usage:user_interaction') {
        extra = '<div class="source-capability">Usage Access: <b>' + (usage.granted ? 'granted' : 'not granted') + '</b>. ' + esc(s.capability_note) + '</div>' +
          '<div class="device-actions row-actions">' +
          (usage.granted ? '' : '<button type="button" class="btn accent small" id="open-usage-settings">Open Usage Access settings</button>') +
          '<button type="button" class="btn ghost small" id="refresh-usage"' + (s.consent === 'enabled' ? '' : ' disabled') + '>Query available history</button></div>';
      } else if (s.source_id === 'ios:in_app:foreground') {
        extra = '<div class="source-capability">' + esc(s.capability_note) + '</div>' +
          '<div class="device-actions row-actions"><button type="button" class="btn accent small" id="record-inapp"' + (s.consent === 'enabled' ? '' : ' disabled') + '>Record in-app timestamp</button></div>';
      } else {
        extra = '<div class="source-capability">' + esc(s.capability_note) + '</div>';
      }
      return '<div class="device-row"><span class="device-dot ' + (sourceRole(s.source_id) % 2 === 0 ? 'teal' : 'coral') + '"></span><div><div class="device-name">' + esc(s.label) + '<small>' + esc(s.evidence_kind) + '</small></div>' +
        '<div class="device-sub">' + esc(s.observation_count || 0) + ' timestamps stored &middot; status: ' + esc(STATUS_LABEL[s.status] || s.status || 'not collected') + (s.last_queried_utc_ms ? ' &middot; last query ' + esc(isoUtc(s.last_queried_utc_ms)) : '') + '</div>' + extra + '</div>' +
        '<div class="device-actions"><span class="source-consent ' + esc(s.consent || 'off') + '">' + esc(CONSENT_LABEL[s.consent] || s.consent || 'off') + '</span>' + action + '</div></div>';
    }).join('') : '<div class="link-empty"><p>No mobile observation sources are registered by this native client.</p></div>';
    els['link-panel'].innerHTML = '<div class="panel-head"><div><div class="panel-kicker">Record &amp; sources</div><h2 class="panel-title">One person&rsquo;s on-device record</h2></div></div>' + rows +
      '<div class="inspector-foot">Sole-user scope: shared or family devices cannot be attributed to one person here. Pausing or stopping collection never deletes stored timestamps. Android Usage Access and foreground refresh only; no background service is started by this client. Encrypted LAN sharing is off until explicitly enabled for a session.</div>';
  }

  function renderTapePanel() {
    var sources = state.api.sources || [];
    var usage = state.api.usageAccess || {};
    var rows = sources.map(function (s) {
      var first = s.first_timestamp_utc_ms != null ? isoUtc(s.first_timestamp_utc_ms) : 'none';
      var last = s.last_timestamp_utc_ms != null ? isoUtc(s.last_timestamp_utc_ms) : 'none';
      return '<div class="tape-summary-row"><div><strong>' + esc(s.label) + '</strong> <span class="meta">' + esc(s.family) + ' &middot; ' + esc(s.evidence_kind) + '</span></div><div class="meta">earliest ' + esc(first) + ' &middot; latest ' + esc(last) + ' &middot; ' + esc(s.observation_count || 0) + ' stored &middot; ' + esc(CONSENT_LABEL[s.consent] || 'not opted in') + '</div></div>';
    }).join('');
    var caps = '';
    if (state.api.platform === 'android') {
      caps = '<p class="panel-note">Android Usage Access queries <code>UsageEvents</code> for <code>USER_INTERACTION</code> timestamps only, asking the OS for its available history from epoch to now without a 28-day recording cutoff. The OS typically retains only a few days; returned coverage is shown honestly and missing periods are unavailable, not quiet. Package names, class names, extras and application identities are projected away immediately and never stored, logged, passed to JavaScript or exported. Query runs only on explicit Refresh while the app is open; no background collection or monitored quiet is implemented. Usage Access status: ' + (usage.granted ? 'granted' : 'not granted (open device Settings from the source card)') + '.</p>';
    } else {
      caps = '<p class="panel-note">This iOS client has no demonstrated device-wide raw history capture. It provides only explicit foreground in-app timestamps triggered by the user in this app; it is not device-wide coverage and does not run in the background. Family Controls/DeviceActivityData access is not claimed or implemented; gaps are unavailable, never quiet.</p>';
    }
    els['tape-panel'].innerHTML = '<div class="tape-head"><div><div class="panel-kicker">Coverage &amp; acquisition limits</div><h2 class="panel-title">Evidence coverage and capability limits</h2></div><span class="chip ghost">No simulated polls</span></div>' + caps +
      '<div class="tape-rows">' + rows + '</div>' +
      '<div class="tape-fields"><strong>Allowlisted fields:</strong><span class="field-chips">' +
      ['device_id', 'source_id', 'evidence_kind', 'timestamp_utc_ms', 'observed_offset_minutes', 'cadence_seconds', 'acquired_utc_ms'].map(function (f) { return '<span class="field-chip">' + esc(f) + '</span>'; }).join('') +
      '</span><strong>Never collected:</strong><span class="field-chips">' +
      ['package names', 'class names', 'event extras', 'titles', 'URLs', 'page content', 'key values', 'cursor positions', 'application identities'].map(function (f) { return '<span class="field-chip never">' + esc(f) + '</span>'; }).join('') + '</span></div>';
  }

  function startPairingCountdown() {
    if (state.pairing.timer) return;
    state.pairing.timer = window.setInterval(function () {
      if (!els['pairing-dialog'] || !els['pairing-dialog'].open) return;
      var lan = state.api && state.api.lan_share;
      if (!lan || !lan.active) return;
      var left = Math.max(0, Math.ceil((state.pairing.deadline - Date.now()) / 1000));
      var node = document.getElementById('lan-countdown');
      if (node) node.textContent = String(left);
      if (left === 0 && !state.pairing.expiring) {
        state.pairing.expiring = true;
        state.pairing.invite = null;
        loadState().then(function () {
          state.pairing.expiring = false;
          if (els['pairing-dialog'].open) renderPairing();
        }).catch(function (err) {
          state.pairing.expiring = false;
          toast(err && err.message ? err.message : String(err));
        });
      }
    }, 1000);
  }

  function renderPairing() {
    if (!state.api) return;
    var lan = state.api.lan_share || { active: false, hosts: [] };
    var pairs = state.api.pairs || [];
    var pairing = state.api.pairing || {};
    var lanHtml = '';
    if (lan.active) {
      if (state.pairing.expiresUs !== lan.expires_utc_us) {
        state.pairing.expiresUs = lan.expires_utc_us;
        state.pairing.deadline = Date.now() + Math.max(0, Number(lan.remaining_seconds || 0)) * 1000;
      }
      var remaining = Math.max(0, Math.ceil((state.pairing.deadline - Date.now()) / 1000));
      lanHtml = '<div class="setup-capability"><h4>Local-network sharing active &middot; encrypted transport</h4><p><strong>' + esc(lan.base_url) + '</strong> is the active LAN pairing URL for this session. Expires in <span id="lan-countdown">' + esc(remaining) + '</span> s or when you Stop sharing. ' + esc(lan.security || '') + '. <button type="button" class="btn ghost small" id="lan-disable">Stop sharing</button></p><p class="source-capability">' + esc(lan.firewall_guidance || '') + '</p></div>';
      startPairingCountdown();
    } else {
      var hostOpts = (lan.hosts || []).map(function (h) { return '<option value="' + esc(h) + '">' + esc(h) + '</option>'; }).join('');
      lanHtml = '<div class="setup-capability"><h4>Local-network sharing is off &middot; local-only</h4><p>No LAN listener is active. Enable a per-session listener on one private LAN interface to pair and sync with another device over authenticated encrypted transport. ' + esc(lan.security || '') + '</p>' +
        ((lan.hosts && lan.hosts.length) ? '<div class="live-controls"><label class="tool-label" for="lan-host">LAN interface</label><select class="input" id="lan-host">' + hostOpts + '</select><button type="button" class="btn accent small" id="lan-enable">Enable LAN sharing for 30 min</button><span class="chip ghost">Explicit opt-in</span></div>' : '<p class="source-capability">No private local-network interface was discovered on this device.</p>') + '</div>';
    }
    var invite = state.pairing.invite;
    var inviteHtml = invite
      ? '<div class="pair-host-top"><div class="qr-box">' + invite.qr_svg + '</div><div class="invite-facts"><div class="fact-line"><span class="k">Manual URL</span><span class="v"><strong>' + esc(invite.url) + '</strong></span></div><div class="fact-line"><span class="k">Short code &middot; single use &middot; expires in 5 minutes</span><span class="v"><strong>' + esc(invite.code) + '</strong></span></div><div class="fact-line"><span class="k">Transport</span><span class="v">Encrypted local-network transport &middot; ' + esc(invite.security || '') + '</span></div><div class="fact-line"><span class="k">QR payload</span><span class="v">' + esc(invite.payload) + '</span></div></div></div><p class="source-capability">The offline QR and URL/code are shown for manual entry on another WebActogram device; no camera scanner is available in this mobile or desktop client. The code is single-use and stored hashed on this device.</p>'
      : '<p class="panel-note">No active invite. Creating one is an explicit pairing action; it shows a local offline QR, URL and short-lived single-use code. No external service is contacted.</p>';
    var pairRows = pairs.length ? pairs.map(function (pair) {
      var last = pair.last_sync_utc_ms ? isoUtc(pair.last_sync_utc_ms) : 'never';
      return '<div class="device-row"><span class="device-dot coral"></span><div><div class="device-name">' + esc(pair.peer_label) + '<small>' + esc(pair.peer_device_id) + '</small></div><div class="device-sub">Pair ' + esc(pair.pair_id) + ' &middot; sync status: <b>' + esc(pair.last_sync_status || 'not synced yet') + '</b> &middot; last sync ' + esc(last) + ' &middot; imported ' + esc(pair.last_imported) + ' &middot; exported ' + esc(pair.last_exported) + '<br>Peer URL ' + esc(pair.peer_base_url) + '</div></div><div class="device-actions"><button type="button" class="btn accent small" data-sync-now="' + esc(pair.pair_id) + '">Sync now</button></div></div>';
    }).join('') : '<p class="panel-note">No paired devices yet. Create an invite here, enable LAN sharing on the other instance and enter this URL and short code there, or join an invite created by another device.</p>';
    var deviceRows = (state.api.paired_devices || []).map(function (d) {
      return '<div class="device-row"><span class="device-dot ' + (d.local ? 'teal' : 'coral') + '"></span><div><div class="device-name">' + esc(d.device_id) + (d.local ? ' (this device)' : ' (paired)') + '</div><div class="device-sub">' + esc(d.observation_count || 0) + ' timestamps retained &middot; ' + esc(d.live_tick_count || 0) + ' live ticks</div></div></div>';
    }).join('');
    els['pairing-dialog'].innerHTML = '<div class="modal-frame"><div class="modal-head"><div><div class="modal-kicker">Explicit opt-in pairing &middot; encrypted LAN</div><h2 class="modal-title">Pair &amp; sync</h2><p class="modal-sub">Pair this device with another WebActogram instance over the same trusted private local network. Sharing is off until you enable it for a bounded session; every connection uses an ephemeral X25519 handshake and ChaCha20 + HMAC-SHA256 authenticated encryption, with no external service or plaintext LAN transport.</p></div><button type="button" class="modal-close" data-close-dialog aria-label="Close pairing">&times;</button></div>' +
      '<div class="modal-body"><p class="panel-note pair-note">This device: <strong>' + esc(state.api.device_id) + '</strong> &middot; ' + esc(pairing.transport_security || 'LAN sharing off') + '</p>' + lanHtml +
      '<div class="pair-grid"><div class="pair-col host"><div class="pair-col-kicker"><span class="step-no">Host / either direction</span><span class="chip teal">Local QR + URL + code</span></div><h3>Invite a device</h3><button type="button" class="btn accent small" id="pair-create">Create local invite</button>' + inviteHtml + '</div>' +
      '<div class="pair-col peer"><div class="pair-col-kicker"><span class="step-no">Join an invite</span><span class="chip ghost">Manual URL + short code</span></div><h3>Pair and sync now</h3><label class="tool-label" for="pair-url">Inviter URL (active wa-lan:// URL)</label><input class="date-input pair-input" id="pair-url" type="text" placeholder="wa-lan://192.168.1.10:PORT" autocomplete="off"><label class="tool-label" for="pair-code">Short code</label><input class="date-input pair-input" id="pair-code" type="text" placeholder="16-character code" autocomplete="off"><div class="live-controls"><button type="button" class="btn primary small" id="pair-join">Pair and sync</button><span class="chip ghost">Explicit action required</span></div><p class="source-capability">Both devices must enable LAN sharing and be on the same trusted local network. Only allowlisted timestamps, live sampling runs, cadence, observed offsets and pseudonymous device provenance are exchanged. Unpaired, malformed, stale and replayed requests are rejected; gaps and per-device overlap are preserved, never labeled simultaneous.</p></div></div>' +
      '<h3 class="setup-h2 pair-devices-title">Paired devices</h3><div class="device-list">' + pairRows + '</div><h3 class="setup-h2 pair-devices-title">Device provenance</h3><div class="device-list">' + deviceRows + '</div></div>' +
      '<div class="modal-foot"><div class="note">Local data remains usable offline and is never deleted by pairing or a failed sync; retry Sync now after the peer returns without re-pairing. No background service or automatic sharing runs.</div><div class="right"><button type="button" class="btn ghost" data-close-dialog>Close</button></div></div></div>';
  }

  function openDialog(dialog) { if (!dialog.open) dialog.showModal(); }
  function closeDialog(dialog) { if (dialog.open) dialog.close(); }

  function renderSetup() {
    var s = state.setup; var sources = (state.api.sources || []).filter(function (src) { return src.consent !== 'synced'; });
    var sourceRows = sources.length ? sources.map(function (src) {
      var enabled = src.consent === 'enabled'; var checked = enabled || s.selected.has(src.source_id);
      return '<label class="setup-source-row"><input type="checkbox" data-setup-source="' + esc(src.source_id) + '"' + (checked ? ' checked' : '') + (enabled ? ' disabled' : '') + '><span><strong>' + esc(src.label) + '</strong><span class="source-consent ' + esc(src.consent) + '">' + esc(CONSENT_LABEL[src.consent] || src.consent) + '</span><span class="source-capability">' + esc(src.capability_note) + '</span></span></label>';
    }).join('') : '<div class="setup-refusal">No mobile sources are registered by this client.</div>';
    var sole = s.choice === 'sole'; var shared = s.choice === 'shared'; var canSubmit = sole && s.selected.size > 0;
    var platform = state.api.platform === 'android' ? 'Android' : 'iOS';
    els['setup-dialog'].innerHTML = '<div class="modal-frame"><div class="modal-head"><div><div class="modal-kicker">Deliberate opt-in &middot; one person only</div><h2 class="modal-title">First-use setup</h2><p class="modal-sub">WebActogram serves one person using their own personal, sole-user device. It cannot distinguish people sharing a device, so shared or family device histories are refused rather than guessed.</p></div><button type="button" class="modal-close" data-close-dialog aria-label="Close setup">&times;</button></div>' +
      '<div class="modal-body"><p class="setup-p">Confirm the scope of this device. Collection stays off until you explicitly enable a source; the sole-user attestation is recorded in the native local store with enablement and survives restart. No identifying data is stored. Pause or stop at any time without deleting history.</p>' +
      '<div class="choice-cards"><button type="button" class="choice-card" data-setup-choice="sole" aria-pressed="' + (sole ? 'true' : 'false') + '"><strong><span class="radio"></span>My personal sole-user device</strong><span>I am the only person using this device; its activity can be attributed to me.</span></button>' +
      '<button type="button" class="choice-card" data-setup-choice="shared" aria-pressed="' + (shared ? 'true' : 'false') + '"><strong><span class="radio"></span>Shared or family device</strong><span>More than one person uses this device; activity cannot be attributed to one person.</span></button></div>' +
      (shared ? '<div class="setup-refusal"><strong>Collection refused for shared or family devices.</strong> Pooling their activity under one person would fabricate attribution and violate the privacy boundary. No source can be enabled from this choice.</div>' : '') +
      (sole ? '<h3 class="setup-h2">Choose sources to enable</h3><p class="setup-p">Each selected source exposes only timestamp evidence. No package names, class names, event extras, app identities, titles, URLs, page text, key values or cursor positions are selected, stored, logged, passed to JavaScript or exported.</p><div class="setup-source-list">' + sourceRows + '</div>' +
        '<div class="setup-capability"><h4>Included in this ' + esc(platform) + ' client</h4><p>Offline R1a-styled observation graph with lanes, day/time display, bin inspection, evidence states, native local persistence, sole-user attestation, pause/stop, full-history JSON/CSV observation exports plus current-view SVG/PNG graph exports, and explicit session-only encrypted LAN pairing and sync over a private local network. Android uses optional Usage Access USER_INTERACTION timestamps (sparse indirect evidence); iOS uses explicit foreground in-app timestamps only. Optional research/screening layers are later milestones. Explicitly enabled encrypted LAN pairing and sync are shipped; no simulated input or clinical claims are shipped in this client.</p></div>' : '') +
      '</div><div class="modal-foot"><div class="note">WebActogram is not a medical device and does not diagnose, score or validate sleep. Missing periods and gaps are unavailable, not quiet.</div><div class="right"><button type="button" class="btn ghost" data-close-dialog>Cancel</button><button type="button" class="btn accent" id="setup-submit"' + (canSubmit ? '' : ' disabled') + '>Enable selected sources</button></div></div></div>';
  }

  function renderExport() {
    var h = state.api.history || {};
    var fields = ['device_id', 'source_id', 'evidence_kind', 'timestamp_utc_ms', 'timestamp_utc_us', 'timestamp_utc', 'observed_offset_minutes', 'cadence_seconds', 'acquired_utc_ms'];
    els['export-dialog'].innerHTML = '<div class="modal-frame"><div class="modal-head"><div><div class="modal-kicker">Local export &middot; full history</div><h2 class="modal-title">Export stored observations</h2><p class="modal-sub">JSON and CSV always include every stored observation. SVG and PNG graph exports show the current derived view only. Fields are allowlisted: no package/class identities, titles, URLs, content, keys, cursor positions or profile paths can appear.</p></div><button type="button" class="modal-close" data-close-dialog aria-label="Close export">&times;</button></div>' +
      '<div class="modal-body"><p class="panel-note">Stored observations: <strong>' + esc(h.observation_count || 0) + '</strong>. Exported record count: <strong>' + esc(h.observation_count || 0) + '</strong> (full store).</p><div class="export-fields">' + fields.map(function (f) { return '<span class="field-chip">' + esc(f) + '</span>'; }).join('') + '</div>' +
      '<p class="panel-note">Exports are generated locally into this app&rsquo;s documents area and are never uploaded or shared automatically.</p>' +
      '<div class="export-actions"><button type="button" class="btn accent" id="download-json">Save JSON</button><button type="button" class="btn primary" id="download-csv">Save CSV</button><button type="button" class="btn ghost" id="download-svg">Save SVG graph</button><button type="button" class="btn ghost" id="download-png">Save PNG graph</button></div></div>' +
      '<div class="modal-foot"><div class="note">No external service or network export is used.</div><div class="right"><button type="button" class="btn ghost" data-close-dialog>Close</button></div></div></div>';
  }

  function buildGraphSvg() {
    var view = state.view; if (!view) throw new Error('No graph view loaded');
    var binsPerDay = view.binsPerDay; var cols = binsPerDay * (state.doublePlot ? 2 : 1); var vis = visibleSources();
    var cellW = 9, cellH = 17, labelW = 84, top = 68, rowH = cellH + 2, chartW = cols * cellW, width = labelW + chartW + 22, height = top + view.days.length * rowH + 48;
    var parts = [];
    parts.push('<svg xmlns="http://www.w3.org/2000/svg" width="' + width + '" height="' + height + '" viewBox="0 0 ' + width + ' ' + height + '" role="img" aria-label="WebActogram digital actogram graph">');
    parts.push('<defs><pattern id="waHatch" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="4" height="4" fill="#D8D4C8"/><line x1="0" y1="0" x2="0" y2="4" stroke="#666E69" stroke-width="1"/></pattern></defs>');
    parts.push('<rect width="' + width + '" height="' + height + '" fill="#F7F3EA"/>');
    parts.push('<text x="14" y="24" font-family="Georgia, serif" font-size="19" font-weight="700" fill="#13201D">WebActogram digital actogram</text>');
    parts.push('<text x="14" y="42" font-family="Consolas, monospace" font-size="9.5" fill="#33433F">' + xmlEscape(state.rangeStart + ' to ' + state.rangeEnd + ' / ' + offsetLabel(state.offset) + ' display / ' + state.binMin + '-min bins / ' + (state.doublePlot ? '48-h double' : '24-h')) + '</text>');
    var lx = 14;
    parts.push('<rect x="' + lx + '" y="51" width="13" height="9" fill="#0C6B63"/><text x="' + (lx + 17) + '" y="59" font-family="Consolas, monospace" font-size="8.5" fill="#33433F">Direct in-app timestamp</text>'); lx += 148;
    parts.push('<rect x="' + lx + '" y="51" width="13" height="9" fill="#F3EDDF" stroke="#9A6A12" stroke-dasharray="2 2"/><circle cx="' + (lx + 6.5) + '" cy="55.5" r="2.3" fill="none" stroke="#9A6A12"/><text x="' + (lx + 17) + '" y="59" font-family="Consolas, monospace" font-size="8.5" fill="#33433F">Indirect history</text>'); lx += 116;
    parts.push('<rect x="' + lx + '" y="51" width="13" height="9" fill="url(#waHatch)"/><text x="' + (lx + 17) + '" y="59" font-family="Consolas, monospace" font-size="8.5" fill="#33433F">Unavailable / gap</text>');
    view.days.forEach(function (day, dayIdx) {
      var y = top + dayIdx * rowH; var dp = dateInfo(day.date);
      parts.push('<text x="6" y="' + (y + 11) + '" font-family="Consolas, monospace" font-size="8.5" fill="#33433F">' + xmlEscape(dp.dow + ' ' + dp.dd + ' ' + dp.mon) + '</text>');
      for (var col = 0; col < cols; col++) {
        var half = col >= binsPerDay ? 1 : 0; var localBin = col % binsPerDay; var actualIdx = dayIdx + half;
        if (actualIdx >= view.days.length) continue;
        var actualDay = view.days[actualIdx]; var x = labelW + col * cellW;
        if (!vis.length) { parts.push('<rect x="' + x + '" y="' + y + '" width="' + (cellW - 1) + '" height="' + (cellH - 1) + '" fill="url(#waHatch)"/>'); continue; }
        var laneH = Math.max(3, Math.floor((cellH - vis.length + 1) / vis.length));
        vis.forEach(function (s, laneIdx) {
          var info = binStateFor(actualDay, s.source_id, localBin); var ly = y + laneIdx * laneH; var lw = cellW - 2; var lh = Math.max(2, laneH - 1); var color = COLORS[sourceRole(s.source_id) % COLORS.length];
          if (info.state === 'proxy') { parts.push('<rect x="' + x + '" y="' + ly + '" width="' + lw + '" height="' + lh + '" fill="#F3EDDF" stroke="#CFC8B8" stroke-width="0.5"/>'); parts.push('<circle cx="' + (x + lw / 2) + '" cy="' + (ly + lh / 2) + '" r="' + Math.max(1.2, lh / 3) + '" fill="none" stroke="' + color + '" stroke-width="1"/>'); }
          else if (info.state === 'input') { parts.push('<rect x="' + x + '" y="' + ly + '" width="' + lw + '" height="' + lh + '" fill="' + color + '"/>'); parts.push('<line x1="' + (x + lw * 0.3) + '" y1="' + (ly + lh / 2) + '" x2="' + (x + lw * 0.7) + '" y2="' + (ly + lh / 2) + '" stroke="#FFFFFF" stroke-width="1"/>'); }
          else { parts.push('<rect x="' + x + '" y="' + ly + '" width="' + lw + '" height="' + lh + '" fill="url(#waHatch)" stroke="#CFC8B8" stroke-width="0.4"/>'); }
        });
      }
    });
    parts.push('<text x="14" y="' + (height - 16) + '" font-family="Consolas, monospace" font-size="8.5" fill="#5F6D67">' + xmlEscape('Derived display view; stored observations are unchanged. Missing periods and gaps are unavailable, never quiet.') + '</text>');
    parts.push('</svg>');
    return parts.join('');
  }

  function saveText(filename, text) {
    return bridge('saveExport', filename, text, false).then(function (result) {
      toast('Saved ' + filename + (result && result.location ? ' in ' + result.location : '') + '.');
      return result;
    });
  }
  function saveBase64(filename, base64) {
    return bridge('saveExport', filename, base64, true).then(function (result) {
      toast('Saved ' + filename + (result && result.location ? ' in ' + result.location : '') + '.');
      return result;
    });
  }
  function saveGraphSvg() {
    try { var svg = buildGraphSvg(); saveText('webactogram-actogram-' + state.rangeStart + '_' + state.rangeEnd + '.svg', svg).catch(function (e) { toast(e.message || String(e)); }); }
    catch (e) { toast(e.message || String(e)); }
  }
  function saveGraphPng() {
    try {
      var svg = buildGraphSvg();
      var wm = svg.match(/width="(\d+)"/); var hm = svg.match(/height="(\d+)"/);
      var w = wm ? Number(wm[1]) : 1200; var h = hm ? Number(hm[1]) : 800;
      var img = new Image();
      img.onload = function () {
        var canvas = document.createElement('canvas'); canvas.width = w * 2; canvas.height = h * 2;
        var ctx = canvas.getContext('2d'); ctx.scale(2, 2); ctx.drawImage(img, 0, 0, w, h);
        var dataUrl = canvas.toDataURL('image/png'); saveBase64('webactogram-actogram-' + state.rangeStart + '_' + state.rangeEnd + '.png', dataUrl.split(',')[1]).catch(function (e) { toast(e.message || String(e)); });
      };
      img.onerror = function () { toast('PNG graph rendering failed.'); };
      img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
    } catch (e) { toast(e.message || String(e)); }
  }

  function refreshAll() {
    var btn = document.getElementById('btn-refresh'); if (btn) btn.disabled = true;
    return loadState().then(function () {
      var enabled = (state.api.sources || []).filter(function (s) { return s.consent === 'enabled'; });
      if (!enabled.length) { toast('No sources are enabled. Open First-use setup to opt in.'); return null; }
      var chain = Promise.resolve();
      var summaries = [];
      enabled.forEach(function (source) {
        chain = chain.then(function () {
          return bridge('refreshSource', source.source_id).then(function (result) {
            if (!result) return;
            if (result.status === 'ok') summaries.push(source.label + ': ' + (result.inserted || 0) + ' new, ' + (result.duplicates || 0) + ' already stored' + (result.coverage_note ? '; ' + result.coverage_note : ''));
            else summaries.push(source.label + ': ' + (STATUS_LABEL[result.status] || result.status));
          }).catch(function (err) { summaries.push(source.label + ': ' + (err.message || String(err))); });
        });
      });
      return chain.then(function () {
        if (summaries.length) toast(summaries.join(' | '));
        return loadState().then(loadData);
      });
    }).catch(function (err) { toast(err.message || String(err)); }).then(function () { if (btn) btn.disabled = false; });
  }

  function selectCell(button) {
    if (!button || button.disabled) return;
    state.selected = { key: button.getAttribute('data-key'), date: button.getAttribute('data-date'), binIndex: Number(button.getAttribute('data-bin-index')) };
    renderAll();
  }

  function bindEvents() {
    document.addEventListener('click', function (e) {
      var target = e.target.closest ? e.target.closest('button, [data-close-dialog]') : null;
      if (!target) return;
      if (target.hasAttribute('data-close-dialog')) { var dlg = target.closest('dialog'); if (dlg) closeDialog(dlg); return; }
      if (target.id === 'btn-pairing') { state.pairing.invite = null; renderPairing(); openDialog(els['pairing-dialog']); return; }
      if (target.id === 'btn-setup' || target.hasAttribute('data-setup-open')) { state.setup = { choice: null, selected: new Set() }; renderSetup(); openDialog(els['setup-dialog']); return; }
      if (target.id === 'btn-export') { renderExport(); openDialog(els['export-dialog']); return; }
      if (target.id === 'lan-enable') {
        var hostEl = document.getElementById('lan-host');
        var chosenHost = hostEl ? hostEl.value : '';
        bridge('enableLanShare', chosenHost, '1800').then(function () {
          state.pairing.invite = null;
          toast('Local-network sharing enabled for 30 minutes; Stop sharing closes the listener immediately.');
          return reloadAll();
        }).catch(function (err) { toast(err.message || String(err)); });
        return;
      }
      if (target.id === 'lan-disable') {
        bridge('disableLanShare').then(function () {
          state.pairing.invite = null;
          toast('Local-network sharing stopped; the LAN listener is closed.');
          return reloadAll();
        }).catch(function (err) { toast(err.message || String(err)); });
        return;
      }
      if (target.id === 'pair-create') {
        bridge('createPairInvite').then(function (invite) {
          state.pairing.invite = invite;
          renderPairing();
          toast('Local invite created; code is single-use and expires in 5 minutes.');
        }).catch(function (err) { toast(err.message || String(err)); });
        return;
      }
      if (target.id === 'pair-join') {
        var inviterUrl = (document.getElementById('pair-url') || {}).value || '';
        var inviteCode = (document.getElementById('pair-code') || {}).value || '';
        if (!inviterUrl.trim() || !inviteCode.trim()) { toast('Inviter URL and short code are required.'); return; }
        bridge('joinPairInvite', inviterUrl.trim(), inviteCode.trim()).then(function (result) {
          state.pairing.invite = null;
          var sync = result && result.sync && result.sync.results && result.sync.results[0];
          toast('Pairing complete' + (sync ? ': sync ' + sync.status + ', imported ' + (sync.imported || 0) : '') + '.');
          return reloadAll();
        }).catch(function (err) { toast(err.message || String(err)); });
        return;
      }
      if (target.hasAttribute('data-sync-now')) {
        var syncPairId = target.getAttribute('data-sync-now');
        bridge('syncNow', syncPairId).then(function (result) {
          var item = result && result.results && result.results[0];
          toast(item ? ('Sync with ' + item.peer_label + ': ' + item.status + (item.status === 'ok' ? ', imported ' + (item.imported || 0) : '') + '.') : 'No paired device to sync.');
          return reloadAll();
        }).catch(function (err) { toast(err.message || String(err)); });
        return;
      }
      if (target.id === 'btn-refresh') { refreshAll(); return; }
      if (target.id === 'open-usage-settings') { bridge('openUsageAccessSettings').then(function () { toast('Opened Android Usage Access settings. Grant access for this app, then return and Refresh.'); }).catch(function (err) { toast(err.message || String(err)); }); return; }
      if (target.id === 'refresh-usage') { refreshAll(); return; }
      if (target.id === 'record-inapp') {
        bridge('recordInAppTimestamp').then(function (result) {
          if (result && result.status === 'appended') toast('In-app timestamp recorded (foreground-only, explicit tap).');
          else if (result && result.status === 'duplicate') toast('Timestamp already stored; no duplicate added.');
          else toast('Not recorded: ' + (result && result.status ? (STATUS_LABEL[result.status] || result.status) : 'unavailable'));
          return reloadAll();
        }).catch(function (err) { toast(err.message || String(err)); });
        return;
      }
      if (target.id === 'setup-submit') {
        if (state.setup.choice !== 'sole' || !state.setup.selected.size) return;
        var ids = Array.from(state.setup.selected);
        bridge('attestSoleUser').then(function () {
          var chain = Promise.resolve();
          ids.forEach(function (id) { chain = chain.then(function () { return bridge('setConsent', id, 'enable'); }); });
          return chain;
        }).then(function () { closeDialog(els['setup-dialog']); toast('Sole-user attestation recorded; opted in to ' + ids.length + ' source' + (ids.length === 1 ? '' : 's') + '.'); return reloadAll(); })
          .catch(function (err) { toast(err.message || String(err)); });
        return;
      }
      if (target.hasAttribute('data-setup-choice')) { state.setup.choice = target.getAttribute('data-setup-choice'); if (state.setup.choice !== 'sole') state.setup.selected.clear(); renderSetup(); return; }
      if (target.hasAttribute('data-preset')) {
        var p = target.getAttribute('data-preset'); var end = latestLocalDate(); var earliest = earliestLocalDate() || end;
        if (p === '14d') { state.rangeEnd = end; state.rangeStart = addDays(end, -13); if (earliest > state.rangeStart) state.rangeStart = earliest; }
        if (p === '28d') { state.rangeEnd = end; state.rangeStart = addDays(end, -27); if (earliest > state.rangeStart) state.rangeStart = earliest; }
        if (p === 'all') { state.rangeEnd = end; state.rangeStart = earliest; }
        state.rangeTouched = true; state.selected = null; loadData().catch(function (err) { toast(err.message || String(err)); });
        return;
      }
      if (target.hasAttribute('data-bin')) { state.binMin = Number(target.getAttribute('data-bin')); state.selected = null; renderAll(); return; }
      if (target.hasAttribute('data-mode')) { state.doublePlot = target.getAttribute('data-mode') === '48'; renderAll(); return; }
      if (target.hasAttribute('data-source-toggle')) { var id = target.getAttribute('data-source-toggle'); if (state.visible.has(id)) { if (state.visible.size === 1) { toast('At least one source lane stays visible.'); return; } state.visible.delete(id); } else state.visible.add(id); renderAll(); return; }
      if (target.hasAttribute('data-consent-source')) {
        var csid = target.getAttribute('data-consent-source'); var caction = target.getAttribute('data-consent-action');
        bridge('setConsent', csid, caction).then(function () { toast('Collection ' + (caction === 'pause' ? 'paused' : caction === 'stop' ? 'stopped' : 'resumed') + '; stored history is unchanged.'); return reloadAll(); }).catch(function (err) { toast(err.message || String(err)); });
        return;
      }
      if (target.id === 'download-json') { bridgeRaw('exportObservations', 'json').then(function (txt) { return saveText('webactogram-observations-all.json', txt); }).catch(function (err) { toast(err.message || String(err)); }); return; }
      if (target.id === 'download-csv') { bridgeRaw('exportObservations', 'csv').then(function (txt) { return saveText('webactogram-observations-all.csv', txt); }).catch(function (err) { toast(err.message || String(err)); }); return; }
      if (target.id === 'download-svg') { saveGraphSvg(); return; }
      if (target.id === 'download-png') { saveGraphPng(); return; }
      var cell = target.closest('.cell[data-key]'); if (cell) selectCell(cell);
    });
    document.addEventListener('change', function (e) {
      if (e.target.hasAttribute && e.target.hasAttribute('data-setup-source')) {
        var sid = e.target.getAttribute('data-setup-source'); if (e.target.checked) state.setup.selected.add(sid); else state.setup.selected.delete(sid);
        var submit = document.getElementById('setup-submit'); if (submit) submit.disabled = !(state.setup.choice === 'sole' && state.setup.selected.size > 0);
      }
      if (e.target.id === 'range-start') { state.rangeStart = e.target.value; state.rangeTouched = true; if (state.rangeStart && state.rangeEnd && state.rangeStart > state.rangeEnd) state.rangeEnd = state.rangeStart; loadData(); }
      if (e.target.id === 'range-end') { state.rangeEnd = e.target.value; state.rangeTouched = true; if (state.rangeStart && state.rangeEnd && state.rangeEnd < state.rangeStart) state.rangeStart = state.rangeEnd; loadData(); }
    });
    if (els['rows']) {
      els['rows'].addEventListener('keydown', function (e) {
        var cell = e.target.closest ? e.target.closest('.cell[data-key]') : null; if (!cell) return;
        var keys = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }; if (!keys[e.key]) return;
        e.preventDefault(); var row = Number(cell.getAttribute('data-row-idx') || 0); var col = Number(cell.getAttribute('data-col-idx') || 0);
        var next = els['rows'].querySelector('.cell[data-row-idx="' + (row + keys[e.key][1]) + '"][data-col-idx="' + (col + keys[e.key][0]) + '"]:not(:disabled)');
        if (next) { next.focus(); selectCell(next); }
      });
    }
  }

  bindEvents();
  reloadAll();
})();
