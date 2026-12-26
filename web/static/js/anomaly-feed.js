/**
 * Anomaly Feed Widget — SSE-connected real-time anomaly alerts.
 *
 * Namespace: window.WazeDash.anomalyFeed
 * Listens for "anomaly" event type on the shared SSE stream.
 */
window.WazeDash = window.WazeDash || {};
window.WazeDash.anomalyFeed = (function () {
    'use strict';

    let _containerId = null;
    let _sseSource = null;
    let _alerts = [];
    let _totalCount = 0;
    let _scoreSum = 0;

    // ---- helpers ----

    function severityClass(score) {
        if (score >= 70) return 'high';
        if (score >= 30) return 'medium';
        return 'low';
    }

    function typeIcon(anomalyType) {
        switch (anomalyType) {
            case 'time': return 'TIME';
            case 'location': return 'LOC';
            case 'frequency': return 'FREQ';
            default: return 'ANOM';
        }
    }

    function formatTime(ts) {
        if (!ts) return '--';
        try {
            var d = new Date(ts);
            var now = new Date();
            var sameYear = d.getUTCFullYear() === now.getUTCFullYear();
            var datePart = d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' });
            var timePart = String(d.getUTCHours()).padStart(2, '0') + ':' + String(d.getUTCMinutes()).padStart(2, '0');
            return (sameYear ? datePart : d.getUTCFullYear() + ' ' + datePart) + ' ' + timePart + 'Z';
        } catch (_) {
            return ts;
        }
    }

    function renderCard(alert) {
        var sev = severityClass(alert.score);
        var gfBadge = alert.geofence_name
            ? '<span class="anomaly-geofence">' + escapeHTML(alert.geofence_name) + '</span>'
            : '';
        var detail = alert.detail
            ? '<div class="anomaly-detail">' + escapeHTML(alert.detail) + '</div>'
            : '';
        return (
            '<div class="anomaly-card severity-' + sev + '" data-username="' + escapeHTML(alert.username || '') + '" title="Open subject profile">' +
                '<span class="anomaly-score ' + sev + '">' + Math.round(alert.score) + '</span>' +
                '<div class="anomaly-main">' +
                    '<div class="anomaly-line">' +
                        '<span class="anomaly-icon">' + typeIcon(alert.anomaly_type) + '</span>' +
                        '<span class="anomaly-user">' + escapeHTML(alert.username || 'unknown') + '</span>' +
                        '<span class="anomaly-type">' + escapeHTML(alert.anomaly_type || '') + '</span>' +
                        gfBadge +
                        '<span class="anomaly-time">' + formatTime(alert.timestamp) + '</span>' +
                    '</div>' +
                    detail +
                '</div>' +
            '</div>'
        );
    }

    function updateSummary() {
        var countEl = document.getElementById('anomaly-count');
        var avgEl = document.getElementById('anomaly-avg');
        if (countEl) countEl.textContent = _totalCount;
        if (avgEl) avgEl.textContent = _totalCount > 0 ? (_scoreSum / _totalCount).toFixed(1) : '--';
    }

    function renderAll() {
        var container = document.getElementById(_containerId);
        if (!container) return;
        // API returns alerts sorted by score descending; keep that order.
        var html = '';
        for (var i = 0; i < _alerts.length; i++) {
            html += renderCard(_alerts[i]);
        }
        container.innerHTML = html;
        updateSummary();
    }

    function addAlert(alert) {
        _alerts.push(alert);
        // Cap at 200 in the UI
        if (_alerts.length > 200) _alerts.shift();
        _totalCount++;
        _scoreSum += (alert.score || 0);

        // Prepend card for efficiency (reverse chronological)
        var container = document.getElementById(_containerId);
        if (!container) return;
        var tmp = document.createElement('div');
        tmp.innerHTML = renderCard(alert);
        if (container.firstChild) {
            container.insertBefore(tmp.firstElementChild, container.firstChild);
        } else {
            container.appendChild(tmp.firstElementChild);
        }
        // Trim DOM children
        while (container.children.length > 200) {
            container.removeChild(container.lastChild);
        }
        updateSummary();
    }

    // ---- SSE ----

    function connectSSE() {
        // Reuse the existing EventSource if dashboard.js already created one
        // Otherwise create our own
        if (window._sseSource && window._sseSource.readyState !== 2) {
            _sseSource = window._sseSource;
        } else {
            _sseSource = new EventSource('/api/stream');
            window._sseSource = _sseSource;
        }

        _sseSource.addEventListener('message', function (e) {
            try {
                var data = JSON.parse(e.data);
                if (data && data.type === 'anomaly' && data.alert) {
                    addAlert(data.alert);
                }
            } catch (_) { /* ignore parse errors */ }
        });
    }

    // ---- fetch initial data ----

    function fetchInitial() {
        fetch('/api/anomalies?limit=60')
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (data && data.anomalies && data.anomalies.length) {
                    _alerts = data.anomalies;
                    _totalCount = data.anomalies.length;
                    _scoreSum = 0;
                    for (var i = 0; i < data.anomalies.length; i++) {
                        _scoreSum += (data.anomalies[i].score || 0);
                    }
                    renderAll();
                }
            })
            .catch(function () { /* endpoint might not have data yet */ });
    }

    // ---- public API ----

    function bindCardClicks(container) {
        if (!container || container._anomalyClickBound) return;
        container._anomalyClickBound = true;
        container.addEventListener('click', function (ev) {
            var card = ev.target.closest ? ev.target.closest('.anomaly-card') : null;
            if (card && card.dataset.username && typeof openInvestigation === 'function') {
                openInvestigation(card.dataset.username);
            }
        });
    }

    function init(containerId) {
        _containerId = containerId;
        _alerts = [];
        _totalCount = 0;
        _scoreSum = 0;
        bindCardClicks(document.getElementById(containerId));
        fetchInitial();
        connectSSE();
    }

    function destroy() {
        // Don't close shared SSE source
        _sseSource = null;
        _containerId = null;
        _alerts = [];
        _totalCount = 0;
        _scoreSum = 0;
    }

    return { init: init, destroy: destroy };
})();
