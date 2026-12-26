// === HTML Escape Helper (XSS prevention) ===
function escapeHTML(str) {
  if (!str) return '';
  return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// === GridStack Initialization ===
const grid = GridStack.init({
    column: 12,
    cellHeight: 40,
    margin: 6,
    float: true,
    animate: true,
    draggable: { handle: '.widget-header' },
    resizable: { handles: 'e,se,s,sw,w' },
    acceptWidgets: true,
    removable: false,
});

// === Widget System ===

function createWidget(id, title, contentHTML, gridOpts) {
    const actions = `
        <div class="widget-header-actions">
            <button onclick="minimizeWidget('${id}')" title="Minimize">_</button>
            <button onclick="expandWidget('${id}')" title="Expand">&#x25A1;</button>
            <button onclick="closeWidget('${id}')" title="Close">&times;</button>
        </div>`;
    const html = `
        <div class="widget-panel" id="widget-${id}">
            <div class="widget-header">
                <h3>${title}</h3>
                ${actions}
            </div>
            <div class="widget-body">${contentHTML}</div>
        </div>`;

    grid.addWidget({
        id: id,
        content: html,
        ...gridOpts,
    });
}

// Widget content registry
const WIDGET_CONTENT = {
    'stats': () => `
        <div class="stat-row">
            <span class="stat-label">Total Events</span>
            <div class="stat-right">
                <canvas class="sparkline" id="spark-events"></canvas>
                <span class="stat-value" id="stat-total">--</span>
                <span class="stat-delta" id="delta-total"></span>
            </div>
        </div>
        <div class="stat-row">
            <span class="stat-label">Unique Users</span>
            <div class="stat-right">
                <span class="stat-value" id="stat-users">--</span>
            </div>
        </div>
        <div class="stat-row">
            <span class="stat-label">Date Range</span>
            <div class="stat-right">
                <span class="stat-value" id="stat-time">--</span>
            </div>
        </div>
        <div class="stat-row">
            <span class="stat-label">Events/Hour</span>
            <div class="stat-right">
                <canvas class="sparkline" id="spark-rate"></canvas>
                <span class="stat-value" id="stat-rate">--</span>
                <span class="stat-delta" id="delta-rate"></span>
            </div>
        </div>
    `,
    'leaderboard': () => `<div class="leaderboard" id="leaderboard"></div>`,
    'feed': () => `
        <div class="feed-header-bar">
            <span class="live-indicator"><span class="live-dot"></span> LIVE</span>
            <span id="connection-status-feed">Connecting...</span>
        </div>
        <div class="feed-items" id="feed-items"></div>
    `,
    'filters': () => `
        <div class="filter-group">
            <label>Region</label>
            <select id="filter-region" onchange="onFilterChange()">
                <option value="">All Regions</option>
                <option value="europe">Europe</option>
                <option value="americas">Americas</option>
                <option value="asia">Asia</option>
                <option value="oceania">Oceania</option>
                <option value="africa">Africa</option>
            </select>
        </div>
        <div class="filter-group">
            <label>Time Range</label>
            <select id="filter-time" onchange="onFilterChange()">
                <option value="">All Data</option>
                <option value="1">Last Hour</option>
                <option value="6">Last 6 Hours</option>
                <option value="24">Last 24 Hours</option>
                <option value="168">Last Week</option>
                <option value="custom">Custom Range</option>
            </select>
        </div>
        <div class="filter-group" id="date-range-group" style="display: none;">
            <label>From</label>
            <input type="date" id="filter-date-from" onchange="onFilterChange()">
            <label style="margin-top: 8px;">To</label>
            <input type="date" id="filter-date-to" onchange="onFilterChange()">
        </div>
        <div class="filter-group">
            <label>Event Type</label>
            <div class="type-filters" id="type-filters"></div>
        </div>
        <div class="filter-group">
            <label>Track User</label>
            <div style="position: relative;">
                <input type="text" id="user-search" placeholder="Search username..."
                       autocomplete="off" oninput="searchUsers(this.value)" onfocus="showUserDropdown()"
                       onkeydown="if(event.key==='Enter'){event.preventDefault();const v=this.value.trim();if(v)selectUser(v);}">
                <div id="user-dropdown" class="user-dropdown" style="display: none;"></div>
            </div>
            <div id="selected-user" class="selected-user" style="display: none;">
                <span id="selected-user-name"></span>
                <button class="btn-clear" onclick="clearUserFilter()">&times;</button>
            </div>
        </div>
        <div style="margin-top: 12px;">
            <button class="btn btn-ghost btn-small" onclick="resetFilters()">Reset All</button>
        </div>
    `,
    'display': () => `
        <div class="filter-group">
            <label class="checkbox-label">
                <input type="checkbox" id="show-heatmap" checked onchange="toggleHeatmap()">
                Heatmap Layer
            </label>
        </div>
        <div class="filter-group">
            <label class="checkbox-label">
                <input type="checkbox" id="show-markers" onchange="toggleMarkers()">
                Event Markers
            </label>
        </div>
        <div class="filter-group">
            <label class="checkbox-label">
                <input type="checkbox" id="auto-follow" checked>
                Auto-Follow Events
            </label>
            <div class="auto-follow-info" id="auto-follow-info">
                Teleports every 10s
            </div>
        </div>
        <div class="filter-group">
            <label class="checkbox-label">
                <input type="checkbox" id="sound-enabled">
                Sound Notifications
            </label>
        </div>
    `,
};

// === Tabbed Widget System ===

function createTabbedWidget(id, title, tabs, gridOpts) {
  const tabsHTML = tabs.map((t, i) =>
    `<button class="widget-tab${i === 0 ? ' active' : ''}" data-tab="${t.id}" onclick="switchWidgetTab('${id}', '${t.id}')">${t.label}</button>`
  ).join('');
  const panelsHTML = tabs.map((t, i) =>
    `<div class="tab-panel${i === 0 ? ' active' : ''}" id="tab-${id}-${t.id}">${t.content}</div>`
  ).join('');
  const contentHTML = `
    <div class="widget-tabs">${tabsHTML}</div>
    <div class="tab-panels">${panelsHTML}</div>
  `;
  createWidget(id, title, contentHTML, gridOpts);
}

function switchWidgetTab(widgetId, tabId) {
  const widget = document.getElementById(`widget-${widgetId}`);
  if (!widget) return;
  widget.querySelectorAll('.widget-tab').forEach(t => t.classList.toggle('active', t.dataset.tab === tabId));
  widget.querySelectorAll('.tab-panel').forEach(p => p.classList.toggle('active', p.id === `tab-${widgetId}-${tabId}`));
}

WIDGET_CONTENT['intel'] = () => ''; // placeholder - content provided by createTabbedWidget

// === New Widget Content (Tasks 10-15) ===

WIDGET_CONTENT['detail-map'] = () => '<div id="detail-map-container" style="width:100%;height:100%;min-height:200px"></div>';

WIDGET_CONTENT['collector'] = () => `
  <div id="collector-status">
    <div class="collector-regions" id="collector-regions"></div>
    <div class="collector-summary" style="margin-top:8px;border-top:1px solid var(--border);padding-top:8px">
      <div class="stat-row"><span class="stat-label">Total events</span><span class="stat-value" id="coll-rate">--</span></div>
      <div class="stat-row"><span class="stat-label">Last scan</span><span class="stat-value" id="coll-last">--</span></div>
    </div>
  </div>
`;

WIDGET_CONTENT['alerts'] = () => '<div class="alerts-feed" id="alerts-feed">Loading alerts...</div>';

WIDGET_CONTENT['type-breakdown'] = () => `
  <div id="type-breakdown">
    <div class="type-bar-chart" id="type-bar-chart"></div>
    <div class="type-list" id="type-list">Loading...</div>
  </div>
`;

WIDGET_CONTENT['privacy'] = () => '<div class="privacy-list" id="privacy-list">Loading risk scores...</div>';

WIDGET_CONTENT['social-graph'] = () => '<div id="social-graph-container" style="width:100%;height:100%;min-height:240px;position:relative"></div>';

WIDGET_CONTENT['encounter-map'] = () => `
  <div id="encounter-controls" style="display:flex;gap:8px;padding:4px 0;font-size:0.7rem;align-items:center;flex-wrap:wrap">
    <label style="color:var(--text-secondary)">Day:</label>
    <select id="encounter-day" style="background:var(--bg-deep);color:var(--text-primary);border:1px solid var(--border);border-radius:4px;padding:2px 4px;font-size:0.7rem">
      <option value="">All</option>
      <option value="0">Mon</option><option value="1">Tue</option><option value="2">Wed</option>
      <option value="3">Thu</option><option value="4">Fri</option><option value="5">Sat</option><option value="6">Sun</option>
    </select>
    <label style="color:var(--text-secondary)">Hour:</label>
    <input type="range" id="encounter-hour" min="-1" max="23" value="-1" style="width:80px">
    <span id="encounter-hour-label" style="color:var(--text-muted);min-width:30px">All</span>
    <label style="color:var(--text-secondary);margin-left:auto"><input type="checkbox" id="encounter-layer-toggle" checked> Show</label>
  </div>
  <div id="encounter-info" style="padding:2px 0 6px;font-size:0.7rem;color:var(--text-secondary)">Loading encounter data...</div>
  <div id="encounter-list" class="encounter-list"></div>
`;

WIDGET_CONTENT['anomaly-feed'] = () => `
  <div class="anomaly-summary" id="anomaly-summary" style="display:flex;gap:12px;padding:4px 8px;font-size:0.7rem;border-bottom:1px solid var(--border)">
    <span style="color:var(--text-secondary)">Alerts: <strong id="anomaly-count" style="color:var(--primary)">0</strong></span>
    <span style="color:var(--text-secondary)">Avg Score: <strong id="anomaly-avg" style="color:var(--text-primary)">--</strong></span>
  </div>
  <div class="anomaly-items" id="anomaly-items" style="overflow-y:auto;max-height:400px;padding:4px"></div>
`;

// === Deck Preset System ===

const DECK_PRESETS = {
    live: {
        name: 'Live Collection',
        icon: '\u25C9',
        widgets: [
            { id: 'stats', title: 'Statistics', x: 0, y: 0, w: 3, h: 6 },
            { id: 'feed', title: 'Live Feed', x: 0, y: 6, w: 3, h: 16 },
            { id: 'display', title: 'Display', x: 9, y: 0, w: 3, h: 6 },
            { id: 'collector', title: 'Collector Status', x: 9, y: 6, w: 3, h: 7 },
            { id: 'alerts', title: 'System Alerts', x: 9, y: 13, w: 3, h: 9 },
            { id: 'anomaly-feed', title: 'Anomaly Feed', x: 3, y: 0, w: 6, h: 8 },
        ],
        layers: ['heatmap'],
        mapView: { center: [45, 10], zoom: 4 },
    },
    intel: {
        name: 'User Intelligence',
        icon: '\u25C8',
        widgets: [
            { id: 'filters', title: 'Filters', x: 0, y: 0, w: 3, h: 13 },
            { id: 'intel-panel', title: 'Intelligence', x: 0, y: 13, w: 3, h: 9,
              tabs: [
                { id: 'live', label: 'LIVE', contentId: 'feed' },
                { id: 'users', label: 'TOP USERS', contentId: 'leaderboard' },
              ]
            },
            { id: 'display', title: 'Display', x: 9, y: 0, w: 3, h: 6 },
            { id: 'social-graph', title: 'Social Network', x: 3, y: 0, w: 6, h: 13 },
            { id: 'encounter-map', title: 'Encounter Predictions', x: 3, y: 13, w: 6, h: 9 },
        ],
        layers: ['markers'],
        mapView: { center: [45, 10], zoom: 4 },
    },
    analytics: {
        name: 'Traffic Analytics',
        icon: '\u25A3',
        widgets: [
            { id: 'stats', title: 'Statistics', x: 0, y: 0, w: 4, h: 6 },
            { id: 'filters', title: 'Filters', x: 8, y: 0, w: 4, h: 14 },
            { id: 'type-breakdown', title: 'Event Types', x: 0, y: 6, w: 4, h: 8 },
            { id: 'detail-map', title: 'Detail Map', x: 0, y: 14, w: 4, h: 8 },
            { id: 'feed', title: 'Live Feed', x: 8, y: 14, w: 4, h: 8 },
        ],
        layers: ['heatmap', 'markers'],
        mapView: { center: [30, 0], zoom: 3 },
    },
    risk: {
        name: 'Privacy Risk',
        icon: '\u25B2',
        widgets: [
            { id: 'privacy', title: 'Privacy Risks', x: 0, y: 0, w: 3, h: 12 },
            { id: 'stats', title: 'Statistics', x: 0, y: 12, w: 3, h: 8 },
            { id: 'anomaly-feed', title: 'Anomaly Feed', x: 3, y: 0, w: 6, h: 10 },
            { id: 'feed', title: 'Live Feed', x: 9, y: 0, w: 3, h: 10 },
            { id: 'alerts', title: 'System Alerts', x: 9, y: 10, w: 3, h: 10 },
        ],
        layers: ['markers'],
        mapView: { center: [45, 10], zoom: 4 },
    },
};

let currentDeck = 'live';

function initDeckSelector() {
    const container = document.getElementById('deck-selector');
    if (!container) return;
    Object.entries(DECK_PRESETS).forEach(([key, deck]) => {
        const btn = document.createElement('button');
        btn.className = 'deck-btn' + (key === 'live' ? ' active' : '');
        btn.dataset.deck = key;
        btn.innerHTML = `<span class="deck-icon">${deck.icon}</span> ${deck.name}`;
        btn.onclick = () => switchDeck(key);
        container.appendChild(btn);
    });
}

function switchDeck(deckKey) {
    const deck = DECK_PRESETS[deckKey];
    if (!deck) return;
    currentDeck = deckKey;

    // Update active button
    document.querySelectorAll('.deck-btn').forEach(b => b.classList.remove('active'));
    document.querySelector(`.deck-btn[data-deck="${deckKey}"]`)?.classList.add('active');

    // Clear all widgets
    grid.removeAll();

    // Add widgets for this deck
    deck.widgets.forEach(w => {
        if (w.tabs) {
            createTabbedWidget(w.id, w.title, w.tabs.map(t => ({
                id: t.id,
                label: t.label,
                content: WIDGET_CONTENT[t.contentId] ? WIDGET_CONTENT[t.contentId]() : '',
            })), { x: w.x, y: w.y, w: w.w, h: w.h });
        } else {
            const contentFn = WIDGET_CONTENT[w.id];
            if (contentFn) {
                createWidget(w.id, w.title, contentFn(), { x: w.x, y: w.y, w: w.w, h: w.h });
            }
        }
    });

    // Set map layers via the layer bar
    setMapLayers(deck.layers || []);

    // Animate map view
    if (deck.mapView) {
        map.flyTo(deck.mapView.center, deck.mapView.zoom, { duration: 1.5 });
    }

    // Reload data for the new widgets
    loadStats();
    loadSparklines();
    loadLeaderboard();
    if (typeof loadTypes === 'function') loadTypes();
    if (deck.widgets.some(w => w.id === 'feed' || w.id === 'intel-panel')) loadRecentActivity();
    setConnectionStatus(connectionState);
    if (deck.widgets.some(w => w.id === 'collector')) loadCollectorStatus();
    if (deck.widgets.some(w => w.id === 'alerts')) loadAlerts();
    if (deck.widgets.some(w => w.id === 'type-breakdown')) loadTypeBreakdown();
    if (deck.widgets.some(w => w.id === 'privacy')) loadPrivacyLeaderboard();
    if (deck.widgets.some(w => w.id === 'detail-map')) initDetailMap();
    if (deck.widgets.some(w => w.id === 'social-graph') && window.WazeDash?.socialGraph) window.WazeDash.socialGraph.init('social-graph-container');
    if (deck.widgets.some(w => w.id === 'encounter-map') && window.WazeDash?.encounterMap) window.WazeDash.encounterMap.init('encounter-controls');
    if (deck.widgets.some(w => w.id === 'anomaly-feed') && window.WazeDash?.anomalyFeed) window.WazeDash.anomalyFeed.init('anomaly-items');

    // Re-render Leaflet map after GridStack layout changes
    setTimeout(() => map.invalidateSize(), 200);
}

// === Widget Actions ===

function minimizeWidget(id) {
    const el = document.querySelector(`.grid-stack-item[gs-id="${id}"]`);
    if (!el) return;
    const body = el.querySelector('.widget-body');
    if (body.style.display === 'none') {
        body.style.display = '';
        grid.update(el, { h: el._gsOrigH || 5 });
    } else {
        el._gsOrigH = +el.getAttribute('gs-h');
        body.style.display = 'none';
        grid.update(el, { h: 2 });
    }
}

function expandWidget(id) {
    const el = document.querySelector(`.grid-stack-item[gs-id="${id}"]`);
    if (!el) return;
    if (el._gsExpanded) {
        grid.update(el, el._gsOrigPos);
        el._gsExpanded = false;
    } else {
        el._gsOrigPos = {
            x: +el.getAttribute('gs-x'), y: +el.getAttribute('gs-y'),
            w: +el.getAttribute('gs-w'), h: +el.getAttribute('gs-h')
        };
        grid.update(el, { x: 0, y: 0, w: 12, h: 10 });
        el._gsExpanded = true;
    }
}

function closeWidget(id) {
    const el = document.querySelector(`.grid-stack-item[gs-id="${id}"]`);
    if (el) grid.removeWidget(el);
}

// === Map Initialization ===
const map = L.map('map', { zoomControl: false }).setView([45, 10], 4);
L.control.zoom({ position: 'bottomleft' }).addTo(map);

// Keyless dark basemap: Esri World Dark Gray Canvas + reference labels.
const BASEMAP_BASE_URL = 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}';
const BASEMAP_LABEL_URL = 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}';

function addDarkBasemap(targetMap, options) {
    L.tileLayer(BASEMAP_BASE_URL, Object.assign({
        attribution: 'Tiles &copy; Esri &mdash; Esri, DeLorme, NAVTEQ',
        maxZoom: 16,
        opacity: 0.95,
    }, options || {})).addTo(targetMap);
    L.tileLayer(BASEMAP_LABEL_URL, {
        maxZoom: 16,
        opacity: 0.25,
        pane: 'shadowPane',
    }).addTo(targetMap);
}

addDarkBasemap(map);

// Layers
let heatLayer = null;
let markersLayer = L.layerGroup().addTo(map);

// Current filter state
let currentFilters = {
    type: null,
    subtype: null,
    since: null,
    dateFrom: null,
    dateTo: null,
    user: null,
    region: null
};

// User search debounce timer
let userSearchTimer = null;

// Event type colors (cyber theme)
const typeColors = {
    'POLICE': '#3b82f6',
    'JAM': '#f97316',
    'HAZARD': '#facc15',
    'ROAD_CLOSED': '#8b5cf6',
    'ACCIDENT': '#ef4444',
    'CONSTRUCTION': '#64748b'
};

// === Type Badge Config ===
const TYPE_BADGES = {
  ACCIDENT:    { color: '#f87171', bg: 'rgba(248,113,113,0.12)', label: 'ACC' },
  HAZARD:      { color: '#fb923c', bg: 'rgba(251,146,60,0.12)',  label: 'HAZ' },
  JAM:         { color: '#fbbf24', bg: 'rgba(251,191,36,0.12)',  label: 'JAM' },
  POLICE:      { color: '#3b82f6', bg: 'rgba(59,130,246,0.12)',  label: 'POL' },
  ROAD_CLOSED: { color: '#a78bfa', bg: 'rgba(167,139,250,0.12)', label: 'RCL' },
  CHIT_CHAT:   { color: '#34d399', bg: 'rgba(52,211,153,0.12)',  label: 'CHT' },
};

function formatTimeAgo(timestamp) {
  if (!timestamp) return '--';
  const diff = Date.now() - new Date(timestamp).getTime();
  if (diff < 0) return 'just now';
  if (diff < 60000) return 'just now';
  if (diff < 3600000) return `${Math.floor(diff/60000)}m ago`;
  if (diff < 86400000) return `${Math.floor(diff/3600000)}h ago`;
  return `${Math.floor(diff/86400000)}d ago`;
}

// Auto-follow throttling (teleport max once per 10 seconds)
let lastTeleportTime = 0;
const TELEPORT_INTERVAL = 10000;
let pendingTeleport = null;

// Sound notification (short WebAudio chime, no external asset)
let audioCtx = null;

function playNotificationSound() {
    const soundEnabled = document.getElementById('sound-enabled');
    if (!soundEnabled || !soundEnabled.checked) return;
    try {
        audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
        const now = audioCtx.currentTime;
        [880, 1320].forEach((freq, i) => {
            const osc = audioCtx.createOscillator();
            const gain = audioCtx.createGain();
            osc.type = 'sine';
            osc.frequency.value = freq;
            gain.gain.setValueAtTime(0.0001, now + i * 0.09);
            gain.gain.exponentialRampToValueAtTime(0.08, now + i * 0.09 + 0.015);
            gain.gain.exponentialRampToValueAtTime(0.0001, now + i * 0.09 + 0.18);
            osc.connect(gain).connect(audioCtx.destination);
            osc.start(now + i * 0.09);
            osc.stop(now + i * 0.09 + 0.2);
        });
    } catch (err) { /* audio unavailable */ }
}

// === Data Loading Functions ===

function formatDateRange(firstIso, lastIso) {
    if (!firstIso || !lastIso) return '--';
    const first = new Date(firstIso);
    const last = new Date(lastIso);
    if (isNaN(first) || isNaN(last)) return '--';
    const opts = { month: 'short', day: 'numeric' };
    const sameYear = first.getFullYear() === last.getFullYear();
    const firstStr = first.toLocaleDateString(undefined, sameYear ? opts : Object.assign({ year: 'numeric' }, opts));
    const lastStr = last.toLocaleDateString(undefined, Object.assign({ year: 'numeric' }, opts));
    if (firstStr === lastStr) return lastStr;
    return `${firstStr} – ${lastStr}`;
}

async function loadStats() {
    try {
        const res = await fetch('/api/stats');
        const stats = await res.json();
        const totalEl = document.getElementById('stat-total');
        const usersEl = document.getElementById('stat-users');
        if (!totalEl || !usersEl) return;
        totalEl.textContent = (stats.total_events || 0).toLocaleString();
        usersEl.textContent = (stats.unique_users || 0).toLocaleString();
        const timeEl = document.getElementById('stat-time');
        if (timeEl) timeEl.textContent = formatDateRange(stats.first_event, stats.last_event);
        const emptyEl = document.getElementById('empty-state');
        if (emptyEl) emptyEl.hidden = (stats.total_events || 0) > 0;
    } catch (err) {
        console.error('Failed to load stats:', err);
    }
}

// === Sparkline Renderer ===

function drawSparkline(canvas, data, color) {
  if (!canvas || !data || data.length < 2) return;
  const ctx = canvas.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.offsetWidth;
  const h = canvas.offsetHeight;
  canvas.width = w * dpr;
  canvas.height = h * dpr;
  ctx.scale(dpr, dpr);
  const max = Math.max(...data, 1);
  const min = Math.min(...data, 0);
  const range = max - min || 1;
  ctx.clearRect(0, 0, w, h);
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.5;
  ctx.lineJoin = 'round';
  ctx.beginPath();
  data.forEach((v, i) => {
    const x = (i / (data.length - 1)) * w;
    const y = h - ((v - min) / range) * (h - 4) - 2;
    i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
  });
  ctx.stroke();
  // Fill area under curve
  ctx.lineTo(w, h);
  ctx.lineTo(0, h);
  ctx.closePath();
  ctx.fillStyle = color.replace(')', ',0.08)').replace('rgb', 'rgba');
  ctx.fill();
}

async function loadSparklines() {
  try {
    const res = await fetch('/api/timeline?hours=24&buckets=24');
    const data = await res.json();
    if (!data.buckets) return;
    const counts = data.buckets.map(b => b.count);

    const evtCanvas = document.getElementById('spark-events');
    if (evtCanvas) drawSparkline(evtCanvas, counts, '#e8a817');

    const rateCanvas = document.getElementById('spark-rate');
    if (rateCanvas) drawSparkline(rateCanvas, counts, '#3b82f6');

    // Delta: last hour vs previous hour. Suppress noise when both are empty.
    if (counts.length >= 2) {
      const lastHour = counts[counts.length - 1] || 0;
      const prevHour = counts[counts.length - 2] || 0;
      const deltaEl = document.getElementById('delta-total');
      if (deltaEl) {
        if (prevHour === 0 && lastHour === 0) {
          deltaEl.textContent = '';
          deltaEl.className = 'stat-delta';
        } else if (prevHour === 0) {
          deltaEl.textContent = `+${lastHour}`;
          deltaEl.className = 'stat-delta delta-up';
        } else {
          const delta = ((lastHour - prevHour) / prevHour * 100).toFixed(0);
          deltaEl.textContent = `${delta > 0 ? '+' : ''}${delta}%`;
          deltaEl.className = 'stat-delta ' + (delta >= 0 ? 'delta-up' : 'delta-down');
        }
      }
    }

    // Update events/hour stat
    const totalEvents = counts.reduce((a, b) => a + b, 0);
    const rateEl = document.getElementById('stat-rate');
    if (rateEl) rateEl.textContent = (totalEvents / Math.max(counts.length, 1)).toFixed(1);
  } catch (err) {
    console.error('Failed to load sparklines:', err);
  }
}

async function loadTypes() {
    try {
        const res = await fetch('/api/types');
        const types = await res.json();
        const container = document.getElementById('type-filters');
        container.innerHTML = '';

        types.forEach(t => {
            const color = typeColors[t.type] || '#64748b';
            const hasSubtypes = t.subtypes && t.subtypes.length > 0;

            const group = document.createElement('div');
            group.className = 'type-group';

            const header = document.createElement('div');
            header.className = 'type-group-header';

            if (hasSubtypes) {
                const expandBtn = document.createElement('button');
                expandBtn.className = 'type-expand';
                expandBtn.innerHTML = '▶';
                expandBtn.dataset.type = t.type;
                expandBtn.onclick = (e) => {
                    e.stopPropagation();
                    toggleSubtypes(expandBtn);
                };
                header.appendChild(expandBtn);
            }

            const chip = document.createElement('div');
            chip.className = 'type-chip';
            chip.dataset.type = t.type;
            chip.innerHTML = `<span class="dot" style="background: ${color}"></span>${t.type}<span class="count">${t.count.toLocaleString()}</span>`;
            chip.onclick = () => selectType(chip);
            header.appendChild(chip);

            group.appendChild(header);

            if (hasSubtypes) {
                const subtypesContainer = document.createElement('div');
                subtypesContainer.className = 'subtypes-container';
                subtypesContainer.dataset.parentType = t.type;

                t.subtypes.forEach(st => {
                    const subChip = document.createElement('div');
                    subChip.className = 'subtype-chip';
                    subChip.dataset.type = t.type;
                    subChip.dataset.subtype = st.subtype;
                    const displayName = st.subtype.replace(t.type + '_', '').replace(/_/g, ' ');
                    subChip.innerHTML = `<span class="dot" style="background: ${color}"></span>${displayName}<span class="count">${st.count.toLocaleString()}</span>`;
                    subChip.onclick = () => selectSubtype(subChip);
                    subtypesContainer.appendChild(subChip);
                });

                group.appendChild(subtypesContainer);
            }

            container.appendChild(group);
        });
    } catch (err) {
        console.error('Failed to load types:', err);
    }
}

// Toggle subtypes visibility
function toggleSubtypes(expandBtn) {
    const type = expandBtn.dataset.type;
    const subtypesContainer = document.querySelector(`.subtypes-container[data-parent-type="${type}"]`);

    if (subtypesContainer) {
        const isExpanded = subtypesContainer.classList.contains('expanded');
        subtypesContainer.classList.toggle('expanded');
        expandBtn.classList.toggle('expanded');
        expandBtn.innerHTML = isExpanded ? '▶' : '▼';
    }
}

// Select a single type (exclusive selection)
function selectType(chip) {
    const wasActive = chip.classList.contains('active');

    document.querySelectorAll('.type-chip, .subtype-chip').forEach(c => c.classList.remove('active'));

    if (!wasActive) {
        chip.classList.add('active');
        currentFilters.type = chip.dataset.type;
        currentFilters.subtype = null;
    } else {
        currentFilters.type = null;
        currentFilters.subtype = null;
    }

    applyFilters();
}

// Select a subtype
function selectSubtype(chip) {
    const wasActive = chip.classList.contains('active');

    document.querySelectorAll('.type-chip, .subtype-chip').forEach(c => c.classList.remove('active'));

    if (!wasActive) {
        chip.classList.add('active');
        currentFilters.type = chip.dataset.type;
        currentFilters.subtype = chip.dataset.subtype;
    } else {
        currentFilters.type = null;
        currentFilters.subtype = null;
    }

    applyFilters();
}

// Handle filter changes
function onFilterChange() {
    const timeValue = document.getElementById('filter-time').value;
    const regionValue = document.getElementById('filter-region').value;
    const dateRangeGroup = document.getElementById('date-range-group');

    currentFilters.region = regionValue || null;

    if (timeValue === 'custom') {
        dateRangeGroup.style.display = 'block';
        currentFilters.since = null;
        currentFilters.dateFrom = document.getElementById('filter-date-from').value || null;
        currentFilters.dateTo = document.getElementById('filter-date-to').value || null;
    } else {
        dateRangeGroup.style.display = 'none';
        currentFilters.since = timeValue || null;
        currentFilters.dateFrom = null;
        currentFilters.dateTo = null;
    }

    applyFilters();
}

// Apply all filters
function applyFilters() {
    loadHeatmap();
    if (document.getElementById('show-markers').checked) {
        loadMarkers();
    }
    loadStats();
}

// Reset filters
function resetFilters() {
    document.getElementById('filter-region').value = '';
    document.getElementById('filter-time').value = '';
    document.getElementById('filter-date-from').value = '';
    document.getElementById('filter-date-to').value = '';
    document.getElementById('date-range-group').style.display = 'none';
    document.getElementById('user-search').value = '';
    document.getElementById('selected-user').style.display = 'none';
    document.querySelectorAll('.type-chip.active, .subtype-chip.active').forEach(c => c.classList.remove('active'));
    document.querySelectorAll('.subtypes-container').forEach(c => c.classList.remove('expanded'));
    document.querySelectorAll('.type-expand').forEach(c => {
        c.classList.remove('expanded');
        c.innerHTML = '▶';
    });

    currentFilters = { type: null, subtype: null, since: null, dateFrom: null, dateTo: null, user: null, region: null };
    applyFilters();
    loadStats();
}

// Build URL with current filters
function buildFilterUrl(baseUrl) {
    let url = baseUrl + '?';
    if (currentFilters.type) url += `type=${currentFilters.type}&`;
    if (currentFilters.subtype) url += `subtype=${encodeURIComponent(currentFilters.subtype)}&`;
    if (currentFilters.since) url += `since=${currentFilters.since}&`;
    if (currentFilters.dateFrom) url += `from=${currentFilters.dateFrom}&`;
    if (currentFilters.dateTo) url += `to=${currentFilters.dateTo}&`;
    if (currentFilters.user) url += `user=${encodeURIComponent(currentFilters.user)}&`;
    if (currentFilters.region) url += `region=${currentFilters.region}&`;
    return url;
}

// === User Search ===

async function searchUsers(query) {
    clearTimeout(userSearchTimer);
    userSearchTimer = setTimeout(async () => {
        const dropdown = document.getElementById('user-dropdown');
        if (!query || query.length < 2) {
            dropdown.style.display = 'none';
            return;
        }

        try {
            const res = await fetch(`/api/users?q=${encodeURIComponent(query)}&limit=20`);
            const users = await res.json();

            if (users.length > 0) {
                dropdown.innerHTML = users.map(u =>
                    `<div class="user-option" onclick="selectUser('${escapeHTML(u.username).replace(/'/g, "\\'")}')">
                        <span>${escapeHTML(u.username)}</span>
                        <span class="count">${u.count} events</span>
                    </div>`
                ).join('');
                dropdown.style.display = 'block';
            } else {
                dropdown.innerHTML = '<div class="user-option" style="color:var(--text-muted)">No users found</div>';
                dropdown.style.display = 'block';
            }
        } catch (err) {
            console.error('User search failed:', err);
        }
    }, 300);
}

function showUserDropdown() {
    const input = document.getElementById('user-search');
    if (input.value.length >= 2) {
        document.getElementById('user-dropdown').style.display = 'block';
    }
}

function selectUser(username) {
    currentFilters.user = username;

    document.getElementById('user-search').value = '';
    document.getElementById('user-dropdown').style.display = 'none';
    document.getElementById('selected-user').style.display = 'flex';
    document.getElementById('selected-user-name').textContent = username;

    applyFilters();

    document.getElementById('status-text').textContent = 'Tracking user: ' + username;
}

function clearUserFilter() {
    currentFilters.user = null;
    document.getElementById('selected-user').style.display = 'none';
    document.getElementById('user-search').value = '';
    applyFilters();
}

// Hide dropdown when clicking outside
document.addEventListener('click', (e) => {
    if (!e.target.closest('#user-search') && !e.target.closest('#user-dropdown')) {
        document.getElementById('user-dropdown').style.display = 'none';
    }
});

// === Map Data Functions ===

async function loadHeatmap() {
    try {
        const url = buildFilterUrl('/api/heatmap');
        const res = await fetch(url);
        const data = await res.json();

        if (heatLayer) {
            map.removeLayer(heatLayer);
            heatLayer = null;
        }

        if (data.length > 0) {
            let maxIntensity = 0;
            for (let i = 0; i < data.length; i++) {
                if (data[i][2] > maxIntensity) maxIntensity = data[i][2];
            }
            heatLayer = L.heatLayer(data, {
                radius: 32,
                blur: 22,
                maxZoom: 17,
                max: maxIntensity || 1,
                minOpacity: 0.35,
                gradient: {
                    0.0: '#1a1008',
                    0.2: '#3d2608',
                    0.4: '#6b4310',
                    0.6: '#9b6a15',
                    0.8: '#c9901a',
                    1.0: '#e8a817'
                }
            });

            if (MAP_LAYERS.heatmap.active) {
                heatLayer.addTo(map);
                MAP_LAYERS.heatmap.layer = heatLayer;
            }
        }

        let filterInfo = '';
        if (currentFilters.subtype) {
            filterInfo = ` (${currentFilters.subtype})`;
        } else if (currentFilters.type) {
            filterInfo = ` (${currentFilters.type})`;
        }
        document.getElementById('status-text').textContent =
            `Showing ${data.length.toLocaleString()} locations` + filterInfo;
    } catch (err) {
        console.error('Failed to load heatmap:', err);
        document.getElementById('status-text').textContent = 'Heatmap unavailable — data still accessible';
    }
}

async function loadMarkers() {
    try {
        const url = buildFilterUrl('/api/events') + 'limit=500&';
        const res = await fetch(url);
        const events = await res.json();

        markersLayer.clearLayers();

        events.forEach(event => {
            const color = typeColors[event.type] || '#64748b';
            const marker = L.circleMarker([event.latitude, event.longitude], {
                radius: 6,
                fillColor: color,
                color: 'rgba(255,255,255,0.3)',
                weight: 1,
                opacity: 1,
                fillOpacity: 0.9
            });

            marker.bindPopup(`
                <div class="event-popup">
                    <h4>${escapeHTML(event.type)}</h4>
                    <div class="detail"><strong>User:</strong> ${escapeHTML(event.username)}</div>
                    <div class="detail"><strong>Time:</strong> ${event.timestamp.substring(0, 19)}</div>
                    <div class="detail"><strong>Location:</strong> ${event.latitude.toFixed(4)}, ${event.longitude.toFixed(4)}</div>
                    ${event.subtype ? `<div class="detail"><strong>Subtype:</strong> ${escapeHTML(event.subtype)}</div>` : ''}
                </div>
            `);

            markersLayer.addLayer(marker);
        });
        if (MAP_LAYERS.markers.active) {
            if (!map.hasLayer(markersLayer)) markersLayer.addTo(map);
            MAP_LAYERS.markers.layer = markersLayer;
        }
    } catch (err) {
        console.error('Failed to load markers:', err);
    }
}

// Toggle heatmap visibility (from the Display widget)
function toggleHeatmap() {
    const cb = document.getElementById('show-heatmap');
    setHeatmapActive(cb ? cb.checked : !MAP_LAYERS.heatmap.active);
}

// Toggle markers visibility (from the Display widget)
function toggleMarkers() {
    const cb = document.getElementById('show-markers');
    setMarkersActive(cb ? cb.checked : !MAP_LAYERS.markers.active);
}

// === Live Feed & SSE ===

function addFeedItem(data, opts) {
    const feed = document.getElementById('feed-items');
    if (!feed) return;
    const backfill = !!(opts && opts.backfill);

    if (data.type === 'new_event' && data.event) {
        const e = data.event;
        const eventType = e.report_type || e.type || '';
        const badge = TYPE_BADGES[eventType] || { color: '#64748b', bg: 'rgba(100,116,139,0.1)', label: eventType?.substring(0,3) || '???' };
        const age = Date.now() - new Date(e.timestamp || Date.now()).getTime();
        const isNew = age < 300000; // <5 min
        const item = document.createElement('div');
        item.className = 'feed-item' + (isNew ? ' feed-item-new' : '');
        const subtype = e.subtype ? escapeHTML(e.subtype).replace(/_/g, ' ') : eventType;
        item.title = `${eventType}${e.subtype ? ' / ' + e.subtype : ''} — ${e.timestamp || ''}`;
        item.innerHTML = `
            <span class="feed-badge" style="color:${badge.color};background:${badge.bg};border:1px solid ${badge.color}33">${badge.label}</span>
            <button class="feed-user feed-user-link" type="button">${escapeHTML(e.username) || 'anonymous'}</button>
            <span class="feed-location">${(e.latitude || 0).toFixed(2)}, ${(e.longitude || 0).toFixed(2)}</span>
            <span class="feed-time">${formatTimeAgo(e.timestamp)}</span>
        `;
        const userBtn = item.querySelector('.feed-user-link');
        if (userBtn && e.username) {
            userBtn.addEventListener('click', (ev) => {
                ev.stopPropagation();
                openInvestigation(e.username);
            });
        }
        if (subtype && e.subtype) item.dataset.subtype = subtype;

        // Auto-follow: teleport to new event location (throttled)
        const color = typeColors[eventType] || badge.color;
        const autoFollow = document.getElementById('auto-follow');
        if (!backfill && autoFollow && autoFollow.checked && e.latitude && e.longitude) {
            const now = Date.now();
            pendingTeleport = { lat: e.latitude, lng: e.longitude, color: color };

            if (now - lastTeleportTime >= TELEPORT_INTERVAL) {
                lastTeleportTime = now;
                map.flyTo([e.latitude, e.longitude], 14, { duration: 0.8 });

                const pulseMarker = L.circleMarker([e.latitude, e.longitude], {
                    radius: 15,
                    color: color,
                    fillColor: color,
                    fillOpacity: 0.4,
                    weight: 2
                }).addTo(map);

                setTimeout(() => map.removeLayer(pulseMarker), 2500);
                pendingTeleport = null;
            }
        }

        // Make event items clickable to navigate to location
        if (e.latitude && e.longitude) {
            item.classList.add('clickable');
            item.dataset.lat = e.latitude;
            item.dataset.lng = e.longitude;
            item.dataset.type = eventType;
            item.title = 'Click to view on map';
            item.addEventListener('click', () => {
                const lat = parseFloat(item.dataset.lat);
                const lng = parseFloat(item.dataset.lng);
                map.flyTo([lat, lng], 14, { duration: 1 });

                const markerColor = typeColors[item.dataset.type] || '#00d4ff';
                const pulseMarker = L.circleMarker([lat, lng], {
                    radius: 12,
                    color: markerColor,
                    fillColor: markerColor,
                    fillOpacity: 0.4,
                    weight: 2
                }).addTo(map);

                setTimeout(() => map.removeLayer(pulseMarker), 3000);
            });
        }

        feed.prepend(item);

        if (typeof playNotificationSound === 'function') playNotificationSound();
    } else if (data.type === 'status') {
        if (data.alerts_found === 0 && data.new_events === 0) {
            return;
        }

        const item = document.createElement('div');
        item.className = 'feed-item';
        const color = typeColors[data.event_types?.[0]] || '#00d4ff';
        item.innerHTML = `
            <span class="feed-badge" style="color:var(--text-muted);background:rgba(100,116,139,0.1);border:1px solid rgba(100,116,139,0.2)">SCN</span>
            <span class="feed-user">${data.cell_name || 'scan'}</span>
            <span class="feed-location">${data.country || '--'}</span>
            <span class="feed-time">${data.cell_idx}/${data.total_cells} +${data.new_events}</span>
        `;

        document.getElementById('status-text').textContent =
            `[${data.region.toUpperCase()}] ${data.cell_name} (${data.country}) • ${data.alerts_found} alerts, +${data.new_events} new`;

        feed.prepend(item);
    } else {
        return;
    }

    while (feed.children.length > 50) {
        feed.removeChild(feed.lastChild);
    }
}

let connectionState = 'Connecting...';

function setConnectionStatus(text) {
    connectionState = text;
    const toolbar = document.getElementById('connection-status');
    const feed = document.getElementById('connection-status-feed');
    if (toolbar) toolbar.textContent = text;
    if (feed) feed.textContent = text;
}

function connectSSE() {
    setConnectionStatus('Connecting...');

    const eventSource = new EventSource('/api/stream');

    eventSource.onopen = () => {
        setConnectionStatus('Connected');
    };

    eventSource.onmessage = (event) => {
        try {
            const data = JSON.parse(event.data);

            if (data.type === 'connected') {
                setConnectionStatus('Live');
            } else if (data.type === 'heartbeat') {
                // Ignore heartbeats
            } else if (data.type === 'new_event') {
                addFeedItem(data);
                loadStats();
            } else if (data.type === 'status') {
                addFeedItem(data);
            }
        } catch (err) {
            console.error('SSE parse error:', err);
        }
    };

    eventSource.onerror = () => {
        setConnectionStatus('Reconnecting...');
        eventSource.close();
        setTimeout(connectSSE, 5000);
    };
}

async function loadRecentActivity() {
    try {
        const res = await fetch('/api/recent-activity');
        const events = await res.json();
        const feed = document.getElementById('feed-items');
        if (!feed) return;
        feed.innerHTML = '';
        if (!events.length) {
            feed.innerHTML = '<div class="feed-empty">No events yet. Run <code>waze demo</code> or <code>waze start -b</code> to begin collecting.</div>';
            return;
        }

        // events are newest-first; addFeedItem prepends, so add oldest first.
        events.slice(0, 12).reverse().forEach(e => {
            addFeedItem({
                type: 'new_event',
                event: {
                    ...e,
                    report_type: e.type
                }
            }, { backfill: true });
        });
    } catch (err) {
        console.error('Failed to load recent activity:', err);
    }
}

async function loadLeaderboard() {
    try {
        const res = await fetch('/api/leaderboard?limit=10');
        const users = await res.json();
        const container = document.getElementById('leaderboard');

        container.innerHTML = users.map(user => {
            let rankClass = 'normal';
            if (user.rank === 1) rankClass = 'gold';
            else if (user.rank === 2) rankClass = 'silver';
            else if (user.rank === 3) rankClass = 'bronze';

            return `
                <div class="leaderboard-item clickable-row" data-username="${escapeHTML(user.username)}" title="Open subject profile">
                    <span class="leaderboard-rank ${rankClass}">${user.rank}</span>
                    <span class="leaderboard-username">${escapeHTML(user.username)}</span>
                    <span class="leaderboard-count">${user.count.toLocaleString()}</span>
                </div>
            `;
        }).join('');
        container.querySelectorAll('.leaderboard-item[data-username]').forEach(el => {
            el.addEventListener('click', () => openInvestigation(el.dataset.username));
        });
    } catch (err) {
        console.error('Failed to load leaderboard:', err);
    }
}

// === Map Layer Toggle Toolbar ===

const MAP_LAYERS = {
  heatmap:   { name: 'Heatmap',    icon: 'HEAT', active: true,  layer: null },
  markers:   { name: 'Events',     icon: 'ALL',  active: false, layer: null },
  police:    { name: 'Police',     icon: 'POL',  active: false, layer: null },
  jams:      { name: 'Jams',       icon: 'JAM',  active: false, layer: null },
  hazards:   { name: 'Hazards',    icon: 'HAZ',  active: false, layer: null },
  accidents: { name: 'Accidents',  icon: 'ACC',  active: false, layer: null },
  grid:      { name: 'Grid Cells', icon: 'GRID', active: false, layer: null },
};

function initLayerBar() {
  const bar = document.getElementById('layer-bar');
  if (!bar) return;
  bar.innerHTML = '';
  Object.entries(MAP_LAYERS).forEach(([key, cfg]) => {
    const btn = document.createElement('button');
    btn.className = 'layer-btn' + (cfg.active ? ' active' : '');
    btn.dataset.layer = key;
    btn.innerHTML = `<span class="layer-icon">${cfg.icon}</span>`;
    btn.title = cfg.name;
    btn.onclick = () => toggleMapLayer(key);
    bar.appendChild(btn);
  });

  // 3D Globe toggle
  const globeBtn = document.createElement('button');
  globeBtn.className = 'layer-btn globe-toggle';
  globeBtn.innerHTML = '3D';
  globeBtn.title = 'Toggle 3D Globe';
  globeBtn.onclick = toggleGlobe;
  bar.appendChild(globeBtn);
}

function toggleMapLayer(key) {
  const cfg = MAP_LAYERS[key];
  if (!cfg) return;
  const next = !cfg.active;
  if (key === 'heatmap') { setHeatmapActive(next); return; }
  if (key === 'markers') { setMarkersActive(next); return; }
  cfg.active = next;
  document.querySelector(`.layer-btn[data-layer="${key}"]`)
    ?.classList.toggle('active', cfg.active);

  if (cfg.active) {
    loadLayerData(key);
  } else if (cfg.layer) {
    map.removeLayer(cfg.layer);
    cfg.layer = null;
  }
}

function setHeatmapActive(active) {
  const cfg = MAP_LAYERS.heatmap;
  cfg.active = active;
  document.querySelector('.layer-btn[data-layer="heatmap"]')?.classList.toggle('active', active);
  const cb = document.getElementById('show-heatmap');
  if (cb) cb.checked = active;
  if (active) {
    if (heatLayer) { heatLayer.addTo(map); cfg.layer = heatLayer; }
    else loadHeatmap();
  } else {
    if (heatLayer && map.hasLayer(heatLayer)) map.removeLayer(heatLayer);
    cfg.layer = null;
  }
}

function setMarkersActive(active) {
  const cfg = MAP_LAYERS.markers;
  cfg.active = active;
  document.querySelector('.layer-btn[data-layer="markers"]')?.classList.toggle('active', active);
  const cb = document.getElementById('show-markers');
  if (cb) cb.checked = active;
  if (active) {
    loadMarkers();
  } else {
    markersLayer.clearLayers();
    if (map.hasLayer(markersLayer)) map.removeLayer(markersLayer);
    cfg.layer = null;
  }
}

async function loadLayerData(key) {
  const layerTypeColors = {
    police: '#3b82f6',
    jams: '#fbbf24',
    hazards: '#fb923c',
    accidents: '#f87171',
  };
  const typeMap = {
    police: 'POLICE',
    jams: 'JAM',
    hazards: 'HAZARD',
    accidents: 'ACCIDENT',
  };

  switch (key) {
    case 'heatmap':
      loadHeatmap();
      break;
    case 'markers':
      loadMarkers();
      break;
    case 'police':
    case 'jams':
    case 'hazards':
    case 'accidents':
      await loadTypedMarkers(key, typeMap[key], layerTypeColors[key]);
      break;
    case 'grid':
      await loadGridOverlay();
      break;
  }
}

async function loadTypedMarkers(layerKey, type, color) {
  try {
    const url = buildFilterUrl('/api/events') + `type=${type}&limit=1000&`;
    const res = await fetch(url);
    const events = await res.json();
    if (MAP_LAYERS[layerKey]?.layer) map.removeLayer(MAP_LAYERS[layerKey].layer);
    const markers = events.map(e =>
      L.circleMarker([e.latitude, e.longitude], {
        radius: 5, fillColor: color, color: 'rgba(255,255,255,0.2)',
        weight: 1, fillOpacity: 0.85,
      }).bindPopup(`<b>${escapeHTML(e.type)}</b><br>${escapeHTML(e.username)}<br>${e.timestamp?.substring(0,19)}`)
    );
    MAP_LAYERS[layerKey].layer = L.layerGroup(markers).addTo(map);
  } catch (err) {
    console.error(`Failed to load ${layerKey} layer:`, err);
  }
}

async function loadGridOverlay() {
  try {
    const res = await fetch('/api/grid-cells');
    const cells = await res.json();
    if (MAP_LAYERS.grid?.layer) map.removeLayer(MAP_LAYERS.grid.layer);
    const rects = cells.map(c =>
      L.rectangle([[c.south, c.west], [c.north, c.east]], {
        color: 'rgba(232, 168, 23, 0.3)', weight: 1, fillOpacity: 0.03,
      })
    );
    MAP_LAYERS.grid.layer = L.layerGroup(rects).addTo(map);
  } catch (err) {
    console.error('Failed to load grid overlay:', err);
  }
}

function setMapLayers(layers) {
  Object.entries(MAP_LAYERS).forEach(([key, cfg]) => {
    const shouldBeActive = layers.includes(key);
    if (key === 'heatmap') { setHeatmapActive(shouldBeActive); return; }
    if (key === 'markers') { setMarkersActive(shouldBeActive); return; }
    if (cfg.active !== shouldBeActive) {
      toggleMapLayer(key);
    }
  });
}

// === Time Controls ===

function initTimeControls() {
  const container = document.getElementById('time-controls');
  if (!container) return;
  container.innerHTML = `
    <div class="time-presets">
      <button class="time-btn active" data-hours="">ALL</button>
      <button class="time-btn" data-hours="1">1H</button>
      <button class="time-btn" data-hours="6">6H</button>
      <button class="time-btn" data-hours="24">24H</button>
      <button class="time-btn" data-hours="168">7D</button>
      <button class="time-btn" data-hours="720">30D</button>
    </div>
    <div class="time-jump">
      <input type="datetime-local" id="time-jump-input" title="Jump to date">
    </div>
  `;
  container.querySelectorAll('.time-btn').forEach(btn => {
    btn.onclick = () => {
      container.querySelectorAll('.time-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      currentFilters.since = btn.dataset.hours || null;
      applyFilters();
    };
  });
  document.getElementById('time-jump-input').onchange = (e) => {
    const dt = new Date(e.target.value);
    if (!isNaN(dt)) {
      currentFilters.dateFrom = e.target.value.split('T')[0];
      currentFilters.since = null;
      container.querySelectorAll('.time-btn').forEach(b => b.classList.remove('active'));
      applyFilters();
    }
  };
}

// === Timeline Sparkline ===

function initTimeline() {
  const mapLayer = document.querySelector('.map-layer');
  if (!mapLayer) return;
  const bar = document.createElement('div');
  bar.className = 'timeline-bar';
  bar.id = 'timeline-bar';
  mapLayer.appendChild(bar);
  loadTimelineData();
}

async function loadTimelineData() {
  try {
    const res = await fetch('/api/timeline?hours=24&buckets=48');
    const data = await res.json();
    const bar = document.getElementById('timeline-bar');
    if (!bar || !data.buckets) return;
    const max = Math.max(...data.buckets.map(b => b.count), 1);
    bar.innerHTML = data.buckets.map(b => {
      const h = Math.max(2, (b.count / max) * 24);
      const opacity = 0.3 + (b.count / max) * 0.7;
      return `<div class="timeline-tick" style="height:${h}px;opacity:${opacity}" title="${b.label}: ${b.count} events"></div>`;
    }).join('');
  } catch (err) {
    console.error('Failed to load timeline:', err);
  }
}

// === 3D Globe View (Task 10) ===

let globeInstance = null;
let globeActive = false;

function toggleGlobe() {
  globeActive = !globeActive;
  const mapEl = document.getElementById('map');
  let globeContainer = document.getElementById('globe-container');
  document.querySelector('.globe-toggle')?.classList.toggle('active', globeActive);

  if (globeActive) {
    if (!globeContainer) {
      globeContainer = document.createElement('div');
      globeContainer.id = 'globe-container';
      document.querySelector('.map-layer').appendChild(globeContainer);
    }
    mapEl.style.display = 'none';
    globeContainer.style.display = 'block';
    initGlobe(globeContainer);
  } else {
    mapEl.style.display = 'block';
    if (globeContainer) globeContainer.style.display = 'none';
  }
}

function initGlobe(container) {
  if (globeInstance) {
    refreshGlobeData();
    return;
  }

  const width = container.clientWidth;
  const height = container.clientHeight;

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(60, width / height, 0.1, 1000);
  camera.position.z = 250;

  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setSize(width, height);
  renderer.setPixelRatio(window.devicePixelRatio);
  container.innerHTML = '';
  container.appendChild(renderer.domElement);

  const globe = new ThreeGlobe()
    .globeImageUrl('https://unpkg.com/three-globe/example/img/earth-night.jpg')
    .bumpImageUrl('https://unpkg.com/three-globe/example/img/earth-topology.png');

  scene.add(globe);
  scene.add(new THREE.AmbientLight(0xcccccc, Math.PI));
  scene.add(new THREE.DirectionalLight(0xffffff, 0.6 * Math.PI));

  let isDragging = false;
  container.addEventListener('mousedown', () => isDragging = true);
  container.addEventListener('mouseup', () => isDragging = false);

  function animate() {
    if (!isDragging) globe.rotation.y += 0.002;
    renderer.render(scene, camera);
    if (globeActive) requestAnimationFrame(animate);
  }
  animate();

  window.addEventListener('resize', () => {
    const w = container.clientWidth;
    const h = container.clientHeight;
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    renderer.setSize(w, h);
  });

  globeInstance = { globe, renderer, scene, camera };
  refreshGlobeData();
}

async function refreshGlobeData() {
  if (!globeInstance) return;
  try {
    const res = await fetch('/api/heatmap?limit=2000');
    const data = await res.json();
    const points = data.map(d => ({
      lat: d[0], lng: d[1], size: 0.4, color: '#e8a817'
    }));
    globeInstance.globe
      .pointsData(points)
      .pointAltitude('size')
      .pointColor('color')
      .pointRadius(0.15);
  } catch (err) {
    console.error('Failed to load globe data:', err);
  }
}

// === Detail Map (Task 11) ===

function initDetailMap() {
  setTimeout(async () => {
    const container = document.getElementById('detail-map-container');
    if (!container || container._leafletInit) return;
    container._leafletInit = true;
    const detailMap = L.map(container, { zoomControl: true }).setView([40.4168, -3.7038], 11);
    addDarkBasemap(detailMap, { opacity: 0.9 });
    detailMap._markers = L.layerGroup().addTo(detailMap);

    map.on('click', (e) => {
      detailMap.setView(e.latlng, 13);
    });
    let detailTimer = null;
    detailMap.on('moveend', () => {
      clearTimeout(detailTimer);
      detailTimer = setTimeout(() => loadDetailMarkers(detailMap, detailMap.getCenter()), 250);
    });

    // Start on the most active subject's neighbourhood so the panel is useful.
    try {
      const lead = await fetch('/api/leaderboard?limit=1').then(r => r.json());
      if (lead.length) {
        const profile = await fetch('/api/user/' + encodeURIComponent(lead[0].username)).then(r => r.json());
        const c = profile.center_location;
        if (c && c.lat != null && c.lon != null) {
          detailMap.setView([c.lat, c.lon], 11);
        }
        loadDetailMarkers(detailMap, detailMap.getCenter());
      }
    } catch (err) { /* keep default view */ }

    setTimeout(() => detailMap.invalidateSize(), 200);
  }, 300);
}

async function loadDetailMarkers(detailMap, center) {
  try {
    const bounds = detailMap.getBounds();
    const bbox = [bounds.getSouth(), bounds.getWest(), bounds.getNorth(), bounds.getEast()]
      .map(v => v.toFixed(4)).join(',');
    const res = await fetch(`/api/events?bbox=${bbox}&limit=500`);
    const events = await res.json();
    const group = detailMap._markers || detailMap;
    if (group.clearLayers) group.clearLayers();
    events.forEach(e => {
      const badge = TYPE_BADGES[e.type] || { color: '#64748b' };
      const marker = L.circleMarker([e.latitude, e.longitude], {
        radius: 5, fillColor: badge.color, color: 'rgba(255,255,255,0.4)', weight: 1, fillOpacity: 0.85,
      }).bindPopup(`<b>${escapeHTML(e.type)}</b>${e.subtype ? ' · ' + escapeHTML(e.subtype) : ''}<br>${escapeHTML(e.username)}<br>${e.timestamp ? e.timestamp.substring(0, 19) : ''}`);
      marker.on('click', () => { if (e.username && typeof openInvestigation === 'function') openInvestigation(e.username); });
      if (group.addLayer) group.addLayer(marker); else marker.addTo(detailMap);
    });
  } catch (err) {
    console.error('Detail map load failed:', err);
  }
}

// === Collector Status (Task 12) ===

async function loadCollectorStatus() {
  try {
    const res = await fetch('/api/status');
    const status = await res.json();
    const demoBadge = document.getElementById('demo-badge');
    if (demoBadge) demoBadge.hidden = !status.demo;

    const container = document.getElementById('collector-regions');
    if (!container) return;

    const regions = ['europe', 'americas', 'asia', 'oceania', 'africa'];
    const regionStats = status.regions || {};
    const stale = !!status.stale;
    container.innerHTML = regions.map(r => {
      const s = regionStats[r] || {};
      const events = s.events || 0;
      const users = s.users || 0;
      const dotColor = events > 0 && !stale ? 'var(--accent-green)' : 'var(--text-muted)';
      return `<div class="region-status" title="${users} users · last event ${s.last_event ? formatTimeAgo(s.last_event) : 'n/a'}">
        <span class="region-dot" style="background:${dotColor}"></span>
        <span class="region-name">${r}</span>
        <span class="region-count">${events.toLocaleString()}</span>
      </div>`;
    }).join('');

    const rateEl = document.getElementById('coll-rate');
    const lastEl = document.getElementById('coll-last');
    const total = status.total_events || 0;
    if (rateEl) rateEl.textContent = total.toLocaleString();
    if (lastEl) {
      const ts = status.timestamp || status.last_scan;
      lastEl.textContent = ts ? formatTimeAgo(ts) : '--';
      lastEl.title = ts || '';
    }
  } catch (e) { /* silent */ }
}

// === System Alerts (Task 13) ===

async function loadAlerts() {
  try {
    const res = await fetch('/api/alerts');
    const alerts = await res.json();
    const feed = document.getElementById('alerts-feed');
    if (!feed) return;

    const severityColors = {
      high: { color: '#f87171', bg: 'rgba(248,113,113,0.1)' },
      medium: { color: '#fbbf24', bg: 'rgba(251,191,36,0.1)' },
      info: { color: '#3b82f6', bg: 'rgba(59,130,246,0.1)' },
    };

    feed.innerHTML = alerts.length ? alerts.map(a => {
      const s = severityColors[a.severity] || severityColors.info;
      return `<div class="alert-item" style="border-left:3px solid ${s.color};background:${s.bg}">
        <span class="alert-severity" style="color:${s.color}">${escapeHTML((a.severity || 'info').toUpperCase())}</span>
        <span class="alert-message">${escapeHTML(a.message || '')}</span>
      </div>`;
    }).join('') : '<div style="color:var(--text-muted);padding:12px;text-align:center;font-size:0.8rem">No alerts</div>';
  } catch (e) { /* silent */ }
}

// === Event Type Breakdown (Task 14) ===

async function loadTypeBreakdown() {
  try {
    const res = await fetch('/api/types');
    const types = await res.json();
    const list = document.getElementById('type-list');
    const chart = document.getElementById('type-bar-chart');
    if (!list || !chart) return;

    const total = types.reduce((s, t) => s + t.count, 0) || 1;

    chart.innerHTML = types.map(t => {
      const badge = TYPE_BADGES[t.type] || { color: '#64748b' };
      const pct = (t.count / total * 100).toFixed(1);
      return `<div class="type-bar-segment" style="width:${pct}%;background:${badge.color}" title="${t.type}: ${pct}%"></div>`;
    }).join('');

    list.innerHTML = types.map(t => {
      const badge = TYPE_BADGES[t.type] || { color: '#64748b' };
      const pct = (t.count / total * 100).toFixed(1);
      const subs = (t.subtypes || []).slice(0, 3).map(s =>
        `${escapeHTML(s.subtype.replace(/_/g, ' ').toLowerCase())} ${Number(s.count).toLocaleString()}`
      ).join(' · ');
      return `<div class="type-row">
        <span class="type-dot" style="background:${badge.color}"></span>
        <span class="type-name">${t.type}</span>
        <span class="type-pct">${pct}%</span>
        <span class="type-count">${t.count.toLocaleString()}</span>
      </div>` + (subs ? `<div class="type-subtypes">${subs}</div>` : '');
    }).join('');
  } catch (e) { /* silent */ }
}

// === Privacy Risk Leaderboard (Task 15) ===

async function loadPrivacyLeaderboard() {
  try {
    const res = await fetch('/api/privacy-score/leaderboard?limit=10');
    const users = await res.json();
    const list = document.getElementById('privacy-list');
    if (!list) return;

    if (users.error) {
      list.innerHTML = '<div style="color:var(--text-muted);padding:12px;font-size:0.8rem">Privacy scoring unavailable</div>';
      return;
    }

    list.innerHTML = users.map((u, i) => {
      const score = u.overall_score || 0;
      const backendLevel = (u.risk_level || '').toLowerCase();
      const level = backendLevel === 'moderate' ? 'medium'
        : (backendLevel === 'critical' || backendLevel === 'high' || backendLevel === 'low')
          ? backendLevel
          : (score >= 76 ? 'critical' : score >= 51 ? 'high' : score >= 26 ? 'medium' : 'low');
      const levelColors = {
        critical: { color: '#f87171', bg: 'rgba(248,113,113,0.1)' },
        high: { color: '#fb923c', bg: 'rgba(251,146,60,0.1)' },
        medium: { color: '#fbbf24', bg: 'rgba(251,191,36,0.1)' },
        low: { color: '#34d399', bg: 'rgba(52,211,153,0.1)' },
      };
      const c = levelColors[level];
      return `<div class="privacy-row clickable-row" data-username="${escapeHTML(u.username)}" title="Open subject profile">
        <span class="privacy-rank">${i + 1}</span>
        <span class="privacy-user">${escapeHTML(u.username)}</span>
        <span class="privacy-badge" style="color:${c.color};background:${c.bg}">${level.toUpperCase()}</span>
        <span class="privacy-score" style="color:${c.color}">${score.toFixed(0)}</span>
      </div>`;
    }).join('') || '<div style="color:var(--text-muted);padding:12px;text-align:center;font-size:0.8rem">No data yet</div>';
    list.querySelectorAll('.privacy-row[data-username]').forEach(el => {
      el.addEventListener('click', () => openInvestigation(el.dataset.username));
    });
  } catch (e) {
    const list = document.getElementById('privacy-list');
    if (list) list.innerHTML = '<div style="color:var(--text-muted);padding:12px;font-size:0.8rem">Privacy scoring unavailable</div>';
  }
}

// === Subject Investigation Drawer ===

const SUB_SCORE_LABELS = {
    home_exposure: 'Home location',
    work_exposure: 'Work location',
    schedule_predictability: 'Schedule predictability',
    route_reconstructability: 'Route reconstruction',
    identity_linkage: 'Identity linkage',
    trackability: 'Trackability',
};

const DRAWER_RISK_COLORS = {
    CRITICAL: '#f87171',
    HIGH: '#fb923c',
    MODERATE: '#fbbf24',
    LOW: '#34d399',
};

let currentSubject = null;
let subjectCache = null;

function riskColor(score) {
    if (score > 75) return '#f87171';
    if (score > 50) return '#fb923c';
    if (score > 25) return '#fbbf24';
    return '#34d399';
}

function formatCoords(lat, lon) {
    if (lat == null || lon == null) return '—';
    return `${Number(lat).toFixed(4)}, ${Number(lon).toFixed(4)}`;
}

function renderSubScores(subScores) {
    if (!subScores) return '';
    const rows = Object.entries(SUB_SCORE_LABELS).map(([key, label]) => {
        const value = Number(subScores[key] || 0);
        const color = riskColor(value);
        return `<div class="drawer-bar-row">
            <span class="drawer-bar-label">${label}</span>
            <span class="drawer-bar-track"><span class="drawer-bar-fill" style="width:${Math.max(2, value)}%;background:${color}"></span></span>
            <span class="drawer-bar-value" style="color:${color}">${value.toFixed(0)}</span>
        </div>`;
    }).join('');
    return `<section class="drawer-section">
        <h3>Privacy exposure</h3>
        ${rows}
    </section>`;
}

function renderRoutine(ps) {
    const details = (ps && ps.details) || {};
    const home = details.home_exposure || {};
    const work = details.work_exposure || {};
    const items = [];
    if (home.inferred) {
        items.push(`<div class="drawer-kv"><span>Home</span><strong>${formatCoords(home.latitude, home.longitude)}</strong><em>${home.evidence_count || 0} night reports · ${(home.confidence || 0).toFixed(2)} conf</em></div>`);
    }
    if (work.inferred) {
        items.push(`<div class="drawer-kv"><span>Work</span><strong>${formatCoords(work.latitude, work.longitude)}</strong><em>${work.evidence_count || 0} weekday reports · ${(work.confidence || 0).toFixed(2)} conf</em></div>`);
    }
    if (!items.length) {
        items.push('<div class="drawer-empty">Not enough night or weekday work-hour reports to infer a routine.</div>');
    }
    return `<section class="drawer-section">
        <h3>Inferred routine</h3>
        ${items.join('')}
    </section>`;
}

function renderFingerprint(fp) {
    if (!Array.isArray(fp) || fp.length !== 168) return '';
    const max = Math.max(...fp, 0.0001);
    const days = ['M', 'T', 'W', 'T', 'F', 'S', 'S'];
    let cells = '';
    for (let dow = 0; dow < 7; dow++) {
        for (let hour = 0; hour < 24; hour++) {
            const v = fp[dow * 24 + hour] / max;
            const alpha = v > 0 ? 0.12 + v * 0.88 : 0;
            const bg = alpha > 0 ? `rgba(232,168,23,${alpha.toFixed(2)})` : 'rgba(139,154,181,0.08)';
            cells += `<span class="fp-cell" style="background:${bg}" title="${days[dow]} ${String(hour).padStart(2, '0')}:00 · ${(fp[dow * 24 + hour] * 100).toFixed(1)}%"></span>`;
        }
    }
    const labels = days.map(d => `<span class="fp-day">${d}</span>`).join('');
    return `<section class="drawer-section">
        <h3>Weekly rhythm <span class="drawer-hint">UTC</span></h3>
        <div class="fp-grid-wrap">
            <div class="fp-days">${labels}</div>
            <div class="fp-grid">${cells}</div>
        </div>
    </section>`;
}

function renderTrips(trips) {
    if (!Array.isArray(trips) || !trips.length) return '';
    const totalKm = trips.reduce((s, t) => s + (t.distance_km || 0), 0);
    const totalMin = trips.reduce((s, t) => s + (t.duration_minutes || 0), 0);
    const counts = {};
    trips.forEach(t => { counts[t.trip_type || 'OTHER'] = (counts[t.trip_type || 'OTHER'] || 0) + 1; });
    const typeSummary = Object.entries(counts).sort((a, b) => b[1] - a[1])
        .map(([t, c]) => `${t.replace(/_/g, ' ')} ×${c}`).join(' · ');
    return `<section class="drawer-section">
        <h3>Reconstructed trips</h3>
        <div class="drawer-metrics">
            <div><strong>${trips.length}</strong><span>trips</span></div>
            <div><strong>${totalKm.toFixed(1)} km</strong><span>distance</span></div>
            <div><strong>${(totalMin / 60).toFixed(1)} h</strong><span>driving</span></div>
        </div>
        <div class="drawer-subline">${escapeHTML(typeSummary)}</div>
    </section>`;
}

function renderConnections(social) {
    const conns = (social && social.top_connections) || [];
    if (!conns.length) {
        return `<section class="drawer-section">
            <h3>Co-occurrence links</h3>
            <div class="drawer-empty">No recurring co-occurrences with other reporters.</div>
        </section>`;
    }
    const rows = conns.map(e => {
        const partner = e.source === currentSubject ? e.target : e.source;
        const rel = (e.relationship || 'MATCH').replace(/_/g, ' ');
        return `<div class="drawer-link-row clickable-row" data-username="${escapeHTML(partner)}">
            <span class="drawer-link-user">${escapeHTML(partner)}</span>
            <span class="drawer-link-meta">${rel} · ${e.weight || 0}×</span>
        </div>`;
    }).join('');
    return `<section class="drawer-section">
        <h3>Co-occurrence links</h3>
        ${rows}
    </section>`;
}

function renderAnomalies(anoms) {
    const list = (anoms && anoms.anomalies) || [];
    if (!list.length) {
        return `<section class="drawer-section">
            <h3>Behavioral anomalies</h3>
            <div class="drawer-empty">No statistically significant anomalies.</div>
        </section>`;
    }
    const rows = list.slice(0, 5).map(a => {
        const score = Number(a.score || 0);
        const color = riskColor(score);
        const d = a.details || {};
        let detail = '';
        if (a.type === 'time') detail = `unusual hour ${String(d.hour ?? '?').padStart(2, '0')}:00 (z ${d.z_score ?? '?'})`;
        else if (a.type === 'location') detail = `${d.distance_km ?? '?'} km from usual area`;
        else if (a.type === 'frequency') detail = `${d.direction || 'shift'} ${d.date || ''}: ${d.event_count ?? '?'} vs ${d.baseline_mean ?? '?'}/day`;
        return `<div class="drawer-anom-row">
            <span class="drawer-anom-type">${escapeHTML(a.type || '?')}</span>
            <span class="drawer-anom-detail">${escapeHTML(detail)}</span>
            <span class="drawer-anom-score" style="color:${color}">${score.toFixed(0)}</span>
        </div>`;
    }).join('');
    return `<section class="drawer-section">
        <h3>Behavioral anomalies</h3>
        ${rows}
    </section>`;
}

function renderEventTypes(report) {
    const types = (report && report.event_types) || [];
    if (!types.length) return '';
    const rows = types.map(t => {
        const badge = TYPE_BADGES[t.type] || { color: '#64748b' };
        return `<div class="drawer-type-row">
            <span class="drawer-type-name"><span class="dot" style="background:${badge.color}"></span>${escapeHTML(t.type)}</span>
            <span class="drawer-type-pct">${Number(t.pct || 0).toFixed(0)}%</span>
            <span class="drawer-type-count">${Number(t.count || 0).toLocaleString()}</span>
        </div>`;
    }).join('');
    return `<section class="drawer-section">
        <h3>Report mix</h3>
        ${rows}
    </section>`;
}

function renderInvestigation(username, data) {
    const body = document.getElementById('drawer-body');
    const meta = document.getElementById('drawer-meta');
    if (!body || !meta) return;

    const ps = data.privacy_score || {};
    const report = data.report || {};
    const overall = Number(ps.overall_score || 0);
    const level = ps.risk_level || 'LOW';
    const levelColor = DRAWER_RISK_COLORS[level] || '#8b9ab5';

    meta.textContent = `${(data.region || 'unknown').toUpperCase()} · ${data.total_events || 0} events`;

    body.innerHTML = `
        <section class="drawer-section drawer-risk-hero">
            <div class="drawer-risk-score" style="color:${levelColor}">${overall.toFixed(0)}<span>/100</span></div>
            <div class="drawer-risk-meta">
                <span class="drawer-risk-badge" style="color:${levelColor};border-color:${levelColor}55">${escapeHTML(level)} PRIVACY RISK</span>
                <span class="drawer-hint">weighted composite of six leak vectors</span>
            </div>
        </section>
        ${renderSubScores(ps.sub_scores)}
        ${renderRoutine(ps)}
        ${renderFingerprint(data.fingerprint)}
        ${renderEventTypes(report)}
        ${renderTrips(data.trips)}
        ${renderAnomalies(data.anomalies)}
        ${renderConnections(data.social)}
    `;

    body.querySelectorAll('.drawer-link-row[data-username]').forEach(el => {
        el.addEventListener('click', () => openInvestigation(el.dataset.username));
    });

    const dossierLink = document.getElementById('drawer-dossier-link');
    if (dossierLink) dossierLink.href = `/api/report/${encodeURIComponent(username)}`;

    // Locate on map from top location or last timeline point
    const locations = report.locations || [];
    const point = locations.length
        ? { lat: locations[0].lat, lon: locations[0].lon }
        : (report.timeline && report.timeline[0]
            ? { lat: report.timeline[0].lat, lon: report.timeline[0].lon }
            : null);
    subjectCache = point;
}

async function openInvestigation(username) {
    if (!username) return;
    currentSubject = username;
    const drawer = document.getElementById('investigation-drawer');
    const scrim = document.getElementById('drawer-scrim');
    const body = document.getElementById('drawer-body');
    const meta = document.getElementById('drawer-meta');
    const dossierLink = document.getElementById('drawer-dossier-link');
    if (!drawer || !body) return;

    drawer.classList.add('open');
    drawer.setAttribute('aria-hidden', 'false');
    if (scrim) scrim.hidden = false;
    document.getElementById('drawer-username').textContent = username;
    if (meta) meta.textContent = 'Building profile…';
    if (dossierLink) dossierLink.href = `/api/report/${encodeURIComponent(username)}`;
    body.innerHTML = '<div class="drawer-loading"><span class="spinner"></span> Running routine inference, trip reconstruction and anomaly scoring…</div>';

    try {
        const res = await fetch(`/api/report/${encodeURIComponent(username)}?format=json&narrative=0`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (currentSubject !== username) return;
        renderInvestigation(username, data);
    } catch (err) {
        console.error('Investigation load failed:', err);
        body.innerHTML = `<div class="drawer-empty">Could not build profile for ${escapeHTML(username)}: ${escapeHTML(String(err.message || err))}</div>`;
    }
}

function closeInvestigation() {
    currentSubject = null;
    subjectCache = null;
    const drawer = document.getElementById('investigation-drawer');
    const scrim = document.getElementById('drawer-scrim');
    if (drawer) {
        drawer.classList.remove('open');
        drawer.setAttribute('aria-hidden', 'true');
    }
    if (scrim) scrim.hidden = true;
}

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('drawer-close')?.addEventListener('click', closeInvestigation);
    document.getElementById('drawer-scrim')?.addEventListener('click', closeInvestigation);
    document.getElementById('drawer-focus-map')?.addEventListener('click', () => {
        if (!subjectCache) return;
        map.flyTo([subjectCache.lat, subjectCache.lon], 14, { duration: 1.2 });
        const marker = L.circleMarker([subjectCache.lat, subjectCache.lon], {
            radius: 14, color: '#e8a817', fillColor: '#e8a817', fillOpacity: 0.25, weight: 2,
        }).addTo(map);
        setTimeout(() => map.removeLayer(marker), 6000);
    });
});

// === Initialize Everything ===

document.addEventListener('DOMContentLoaded', () => {
    // 1. GridStack is already initialized at the top of this file

    // 2. Build toolbar components
    initDeckSelector();
    initTimeControls();
    initLayerBar();
    initTimeline();

    // 3. Load default deck (creates widgets and loads data)
    switchDeck('live');

    // 4. Start SSE (feed backfill happens in switchDeck)
    connectSSE();

    // 5. Data refresh intervals
    setInterval(loadStats, 60000);
    setInterval(loadSparklines, 60000);
    setInterval(loadCollectorStatus, 10000);
    setInterval(loadAlerts, 30000);
    setInterval(loadTimelineData, 120000);
    setInterval(loadTypeBreakdown, 60000);

    // Process pending teleports every second
    setInterval(() => {
        const autoFollow = document.getElementById('auto-follow');
        if (autoFollow && autoFollow.checked && pendingTeleport) {
            const now = Date.now();
            if (now - lastTeleportTime >= TELEPORT_INTERVAL) {
                lastTeleportTime = now;
                map.flyTo([pendingTeleport.lat, pendingTeleport.lng], 14, { duration: 0.8 });

                const pulseMarker = L.circleMarker([pendingTeleport.lat, pendingTeleport.lng], {
                    radius: 15,
                    color: pendingTeleport.color,
                    fillColor: pendingTeleport.color,
                    fillOpacity: 0.4,
                    weight: 2
                }).addTo(map);
                setTimeout(() => map.removeLayer(pulseMarker), 2500);

                pendingTeleport = null;
            }
        }
    }, 1000);
});

// Keyboard shortcuts: layer toggles, deck switching (1-4)
document.addEventListener('keydown', (e) => {
    if (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT' || e.target.tagName === 'TEXTAREA') return;

    // Deck switching with number keys
    const deckKeys = { '1': 'live', '2': 'intel', '3': 'analytics', '4': 'risk' };
    if (deckKeys[e.key]) {
        e.preventDefault();
        switchDeck(deckKeys[e.key]);
        return;
    }

    if (e.key === 'Escape') {
        closeInvestigation();
        return;
    }

    switch(e.key.toLowerCase()) {
        case 'h': {
            const heatmapCheckbox = document.getElementById('show-heatmap');
            if (heatmapCheckbox) { heatmapCheckbox.checked = !heatmapCheckbox.checked; toggleHeatmap(); }
            break;
        }
        case 'm': {
            const markersCheckbox = document.getElementById('show-markers');
            if (markersCheckbox) { markersCheckbox.checked = !markersCheckbox.checked; toggleMarkers(); }
            break;
        }
        case 'f': {
            const followCheckbox = document.getElementById('auto-follow');
            if (followCheckbox) followCheckbox.checked = !followCheckbox.checked;
            break;
        }
        case 's': {
            const soundCheckbox = document.getElementById('sound-enabled');
            if (soundCheckbox) soundCheckbox.checked = !soundCheckbox.checked;
            break;
        }
        case 'r':
            resetFilters();
            break;
    }
});
