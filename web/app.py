"""Flask web application for Waze Madrid Logger visualization."""

import html as html_lib
import json
import logging
import os
import queue
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, TypedDict

import yaml
from flask import Flask, Response, jsonify, render_template, request

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analysis import get_user_profile
from anomaly_feed import AnomalyFeed
from database import Database
from ops_diagnostics import read_status_file
from web.event_filters import build_where, parse_event_filters

logger = logging.getLogger(__name__)

app = Flask(__name__)

# Anomaly feed singleton for real-time streaming
_anomaly_feed = AnomalyFeed()

# Global event queue for SSE broadcasting
event_queues = []
event_queues_lock = threading.Lock()

MAX_SSE_CLIENTS = 50

# Stats cache (expensive query - cache for 5 minutes, warmed in background)
_STATS_CACHE_TTL = 300
_ORACLE_RETRY_COOLDOWN_SECONDS = 60


class StatsCache(TypedDict):
    data: dict[str, Any] | None
    expires: float


_stats_cache: StatsCache = {"data": None, "expires": 0.0}
_stats_warming = threading.Event()
_oracle_retry_blocked_until = 0.0
_oracle_retry_last_error: str | None = None

# Connection pool for SQLite databases — avoids opening/closing on every request.
# Maps db_path -> Database instance.  Thread-safe because SQLite connections are
# opened with check_same_thread=False and WAL mode handles concurrent reads.
_db_pool: dict = {}
_db_pool_lock = threading.Lock()

# Status file path for collector updates
STATUS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "collector_status.json"
)

# Project root for config file discovery
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_web_config():
    """Load config, preferring config_oracle.yaml over config.yaml."""
    for config_file in ("config_oracle.yaml", "config.yaml"):
        full_path = os.path.join(_PROJECT_ROOT, config_file)
        if os.path.exists(full_path):
            with open(full_path) as f:
                return yaml.safe_load(f)
    raise FileNotFoundError("No config_oracle.yaml or config.yaml found in project root")


def _get_oracle_database(config: dict[str, Any]):
    """Return an Oracle database when configured and currently reachable."""
    global _oracle_retry_blocked_until, _oracle_retry_last_error

    if config.get("database_type") != "oracle":
        return None

    if time.time() < _oracle_retry_blocked_until:
        return None

    try:
        from database_oracle import Database as OracleDatabase

        db = OracleDatabase(config["oracle_dsn"], config.get("oracle_schema", "waze"))
    except Exception as exc:
        _oracle_retry_blocked_until = time.time() + _ORACLE_RETRY_COOLDOWN_SECONDS
        _oracle_retry_last_error = str(exc)
        if not config.get("sqlite_fallback", False):
            raise
        logger.warning("Oracle unavailable (%s), falling back to SQLite", exc)
        return None

    _oracle_retry_blocked_until = 0.0
    _oracle_retry_last_error = None
    return db


# Database paths - all regional databases (SQLite fallback)
DATA_DIR = os.path.join(_PROJECT_ROOT, "data")
DB_PATHS = {
    "madrid": os.path.join(DATA_DIR, "waze_madrid.db"),
    "europe": os.path.join(DATA_DIR, "waze_europe.db"),
    "americas": os.path.join(DATA_DIR, "waze_americas.db"),
    "asia": os.path.join(DATA_DIR, "waze_asia.db"),
    "oceania": os.path.join(DATA_DIR, "waze_oceania.db"),
    "africa": os.path.join(DATA_DIR, "waze_africa.db"),
}

# Legacy single DB path for compatibility
DB_PATH = DB_PATHS["madrid"]


def _get_pooled_sqlite(db_path: str) -> Database:
    """Return a cached SQLite Database connection, creating one if needed.

    Connections use ``check_same_thread=False`` so they can be shared across
    Flask's threaded request handlers.  WAL mode (set by Database.__init__)
    handles concurrent reads safely.
    """
    with _db_pool_lock:
        if db_path in _db_pool:
            return _db_pool[db_path]
        db = Database(db_path, check_same_thread=False)
        _db_pool[db_path] = db
        return db


def get_db(region=None):
    """Get database connection for a specific region or default.

    If config specifies ``database_type: oracle``, returns an OracleDatabase
    instance.  Otherwise falls back to per-region SQLite files (pooled).
    """
    try:
        config = _load_web_config()
    except Exception:
        config = {}

    oracle_db = _get_oracle_database(config)
    if oracle_db is not None:
        return oracle_db

    if region and region in DB_PATHS:
        return _get_pooled_sqlite(DB_PATHS[region])
    return _get_pooled_sqlite(DB_PATH)


def get_all_dbs():
    """Get connections to all existing databases.

    With Oracle, returns a single ``("all", db)`` pair since all regions live
    in one partitioned table.  With SQLite, returns one pair per region file
    using the connection pool.
    """
    try:
        config = _load_web_config()
    except Exception:
        config = {}

    oracle_db = _get_oracle_database(config)
    if oracle_db is not None:
        return [("all", oracle_db)]

    dbs = []
    for region, path in DB_PATHS.items():
        if os.path.exists(path):
            try:
                dbs.append((region, _get_pooled_sqlite(path)))
            except Exception:
                logger.warning("Failed to open database for region %s", region)
    return dbs


def get_stats_dbs():
    """Get isolated DB connections for stats warmup/refresh work."""
    try:
        config = _load_web_config()
    except Exception:
        config = {}

    oracle_db = _get_oracle_database(config)
    if oracle_db is not None:
        return [("all", oracle_db)]

    dbs = []
    for region, path in DB_PATHS.items():
        if os.path.exists(path):
            try:
                dbs.append((region, Database(path, check_same_thread=False)))
            except Exception:
                logger.warning("Failed to open stats database for region %s", region)
    return dbs


def resolve_user_match(username: str):
    """Resolve a user across all available databases."""
    from user_lookup import find_user_match

    return find_user_match(username, get_all_dbs())


@app.route("/")
def index():
    """Render main map view."""
    return render_template("index.html")


def _query_region_stats(region_db_pair):
    """Query stats for a single region DB (runs in thread pool)."""
    region, db = region_db_pair
    try:
        row = db.execute("""
            SELECT COUNT(*) as count,
                   COUNT(DISTINCT username) as users,
                   MIN(timestamp_utc) as first_event,
                   MAX(timestamp_utc) as last_event
            FROM events
        """).fetchone()
        if row:
            return {
                "count": row["count"] or 0,
                "users": row["users"] or 0,
                "first_event": row["first_event"],
                "last_event": row["last_event"],
            }
    except Exception as e:
        logger.warning("Stats error for %s: %s", region, e)
    return {"count": 0, "users": 0, "first_event": None, "last_event": None}


def _compute_stats():
    """Compute stats from all DBs in parallel, update cache."""
    dbs = get_stats_dbs()
    total_events = 0
    total_unique_users = 0
    first_event = None
    last_event = None

    try:
        with ThreadPoolExecutor(max_workers=len(dbs) or 1) as pool:
            results = pool.map(_query_region_stats, dbs)

        for r in results:
            total_events += r["count"]
            total_unique_users += r["users"]
            fe, le = r["first_event"], r["last_event"]
            if fe and (first_event is None or fe < first_event):
                first_event = fe
            if le and (last_event is None or le > last_event):
                last_event = le
    finally:
        for _, db in dbs:
            try:
                db.close()
            except Exception:
                pass

    result = {
        "total_events": total_events,
        "unique_users": total_unique_users,
        "first_event": first_event,
        "last_event": last_event,
    }
    _stats_cache["data"] = result
    _stats_cache["expires"] = time.time() + _STATS_CACHE_TTL
    return result


def _warm_stats_cache():
    """Background thread that pre-warms the stats cache on startup."""
    _stats_warming.set()
    try:
        _compute_stats()
        logger.info("Stats cache warmed successfully")
    except Exception as e:
        logger.warning("Stats cache warmup failed: %s", e)
    finally:
        _stats_warming.clear()


def _schedule_stats_warmup() -> None:
    """Kick off stats cache warmup once without blocking the request path."""
    if _stats_warming.is_set():
        return
    threading.Thread(target=_warm_stats_cache, daemon=True).start()


@app.route("/api/stats")
def api_stats():
    """Get summary statistics from all databases (cached, parallel queries)."""
    now = time.time()
    if _stats_cache["data"] and now < _stats_cache["expires"]:
        return jsonify(_stats_cache["data"])

    if _stats_warming.is_set():
        # Warmup in progress, return stale data or empty
        if _stats_cache["data"]:
            return jsonify(_stats_cache["data"])
        return jsonify({"total_events": 0, "unique_users": 0, "message": "Computing stats..."})

    _schedule_stats_warmup()
    if _stats_cache["data"]:
        return jsonify(_stats_cache["data"])
    return jsonify({"total_events": 0, "unique_users": 0, "message": "Computing stats..."})


@app.route("/api/events")
def api_events():
    """Get events with optional filters from all databases."""
    filters = parse_event_filters(request.args)
    if filters.error_message:
        return jsonify({"error": filters.error_message}), 400
    limit = max(0, min(request.args.get("limit", 1000, type=int), 10000))

    all_events = []

    for region, db in get_all_dbs():
        region_filter = filters.region_filter
        if region_filter and region != "all" and region != region_filter:
            continue
        try:
            where, p = build_where(filters.conditions, filters.params, region_filter, region)
            limit_sql, limit_params = _db_limit(db, limit)
            query = (
                f"SELECT * FROM events WHERE {where} ORDER BY timestamp_ms DESC" + limit_sql
            )
            rows = db.execute(query, p + limit_params).fetchall()

            for row in rows:
                evt_region = row.get("region", region) if region == "all" else region
                all_events.append(
                    {
                        "id": f"{evt_region}_{row['id']}",
                        "username": row["username"],
                        "latitude": row["latitude"],
                        "longitude": row["longitude"],
                        "timestamp": row["timestamp_utc"],
                        "type": row["report_type"],
                        "subtype": row["subtype"],
                        "region": evt_region,
                    }
                )

        except Exception as e:
            print(f"Events error for {region}: {e}")

    all_events.sort(key=lambda x: x["timestamp"] or "", reverse=True)
    return jsonify(all_events[:limit])


@app.route("/api/heatmap")
def api_heatmap():
    """Get events formatted for heatmap layer from all databases."""
    filters = parse_event_filters(request.args)
    if filters.error_message:
        return jsonify({"error": filters.error_message}), 400

    location_weights = {}

    for region, db in get_all_dbs():
        region_filter = filters.region_filter
        if region_filter and region != "all" and region != region_filter:
            continue
        try:
            where, p = build_where(filters.conditions, filters.params, region_filter, region)
            query = (
                f"SELECT latitude, longitude, COUNT(*) as weight FROM events"
                f" WHERE {where} GROUP BY ROUND(latitude, 4), ROUND(longitude, 4)"
            )
            rows = db.execute(query, p).fetchall()

            for row in rows:
                key = (round(row["latitude"], 4), round(row["longitude"], 4))
                location_weights[key] = location_weights.get(key, 0) + row["weight"]

        except Exception as e:
            print(f"Heatmap error for {region}: {e}")

    heatmap_data = [[lat, lon, weight] for (lat, lon), weight in location_weights.items()]
    return jsonify(heatmap_data)


@app.route("/api/user/<username>")
def api_user(username):
    """Get user profile and events."""
    match = resolve_user_match(username)
    if not match:
        return jsonify({"error": "User not found"}), 404

    profile = get_user_profile(match["db"], username)

    if not profile:
        return jsonify({"error": "User not found"}), 404

    # Remove full events list from profile (too large)
    profile["events"] = profile["events"][-50:]  # Last 50 only
    profile["region"] = match["region"]
    return jsonify(profile)


@app.route("/api/types")
def api_types():
    """Get list of event types with counts and subtypes from all databases."""
    type_counts = {}
    subtype_counts = {}  # {parent_type: {subtype: count}}

    for region, db in get_all_dbs():
        try:
            rows = db.execute("""
                SELECT report_type, subtype, COUNT(*) as count
                FROM events
                GROUP BY report_type, subtype
            """).fetchall()

            for row in rows:
                t = row["report_type"]
                st = row["subtype"] or ""
                count = row["count"]

                # Aggregate total for type
                type_counts[t] = type_counts.get(t, 0) + count

                # Aggregate subtype counts
                if t not in subtype_counts:
                    subtype_counts[t] = {}
                if st:  # Only track non-empty subtypes
                    subtype_counts[t][st] = subtype_counts[t].get(st, 0) + count

        except Exception as e:
            print(f"Types error for {region}: {e}")

    # Build response with subtypes included
    types = []
    for t, c in sorted(type_counts.items(), key=lambda x: -x[1]):
        type_data = {"type": t, "count": c}
        if t in subtype_counts and subtype_counts[t]:
            # Sort subtypes by count descending
            type_data["subtypes"] = [
                {"subtype": st, "count": sc}
                for st, sc in sorted(subtype_counts[t].items(), key=lambda x: -x[1])
            ]
        types.append(type_data)

    return jsonify(types)


@app.route("/api/users")
def api_users():
    """Get list of users with event counts from all databases."""
    search = request.args.get("q", "")
    limit = request.args.get("limit", 50, type=int)

    user_counts = {}

    for region, db in get_all_dbs():
        try:
            if search:
                rows = db.execute(
                    """
                    SELECT username, COUNT(*) as count
                    FROM events
                    WHERE username LIKE ?
                    GROUP BY username
                """,
                    (f"%{search}%",),
                ).fetchall()
            else:
                rows = db.execute("""
                    SELECT username, COUNT(*) as count
                    FROM events
                    GROUP BY username
                """).fetchall()

            for row in rows:
                u = row["username"]
                user_counts[u] = user_counts.get(u, 0) + row["count"]

        except Exception as e:
            print(f"Users error for {region}: {e}")

    users = [
        {"username": u, "count": c}
        for u, c in sorted(user_counts.items(), key=lambda x: -x[1])[:limit]
    ]
    return jsonify(users)


@app.route("/api/leaderboard")
def api_leaderboard():
    """Get top users leaderboard with detailed stats."""
    limit = request.args.get("limit", 10, type=int)

    user_stats = {}

    for region, db in get_all_dbs():
        try:
            rows = db.execute("""
                SELECT username,
                       COUNT(*) as count,
                       COUNT(DISTINCT report_type) as types,
                       MAX(timestamp_utc) as last_seen
                FROM events
                WHERE username != 'anonymous'
                GROUP BY username
            """).fetchall()

            for row in rows:
                u = row["username"]
                if u not in user_stats:
                    user_stats[u] = {"count": 0, "types": set(), "last_seen": None}

                user_stats[u]["count"] += row["count"]
                user_stats[u]["types"].add(row["types"])

                if row["last_seen"]:
                    if (
                        user_stats[u]["last_seen"] is None
                        or row["last_seen"] > user_stats[u]["last_seen"]
                    ):
                        user_stats[u]["last_seen"] = row["last_seen"]

        except Exception as e:
            print(f"Leaderboard error for {region}: {e}")

    # Sort by count and format
    sorted_users = sorted(user_stats.items(), key=lambda x: -x[1]["count"])[:limit]

    leaderboard = []
    for rank, (username, stats) in enumerate(sorted_users, 1):
        leaderboard.append(
            {
                "rank": rank,
                "username": username,
                "count": stats["count"],
                "last_seen": stats["last_seen"],
            }
        )

    return jsonify(leaderboard)


@app.route("/api/stream")
def api_stream():
    """Server-Sent Events endpoint for real-time updates."""

    def generate():
        q = queue.Queue()
        with event_queues_lock:
            if len(event_queues) >= MAX_SSE_CLIENTS:
                err = json.dumps({"type": "error", "message": "Too many connections"})
                yield f"data: {err}\n\n"
                return
            event_queues.append(q)

        try:
            # Send initial connection message
            msg = json.dumps({"type": "connected", "message": "Connected to live feed"})
            yield f"data: {msg}\n\n"

            while True:
                try:
                    # Wait for new events with timeout
                    event = q.get(timeout=30)
                    yield f"data: {json.dumps(event)}\n\n"
                except queue.Empty:
                    # Send heartbeat to keep connection alive
                    yield f"data: {json.dumps({'type': 'heartbeat'})}\n\n"
        finally:
            with event_queues_lock:
                if q in event_queues:
                    event_queues.remove(q)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _db_limit(db, limit: int) -> tuple[str, tuple[int, ...]]:
    """Portable row-limit clause for SQLite and Oracle databases.

    Uses a ``?`` placeholder in both dialects so OracleDatabase's positional
    translation stays in sync when the query has earlier placeholders.
    """
    if getattr(db, "db_type", "") == "oracle":
        return " FETCH FIRST ? ROWS ONLY", (limit,)
    return " LIMIT ?", (limit,)


def _region_status_summary() -> dict[str, Any]:
    """Per-region event counts and recency for the collector status widget."""
    regions: dict[str, Any] = {}
    total = 0
    for region, db in get_all_dbs():
        try:
            if region == "all":
                rows = db.execute(
                    "SELECT region, COUNT(*) AS c, COUNT(DISTINCT username) AS u, "
                    "MAX(timestamp_utc) AS last FROM events GROUP BY region"
                ).fetchall()
                for row in rows:
                    name = row["region"] if isinstance(row, dict) else row[0]
                    count = row["c"] if isinstance(row, dict) else row[1]
                    users = row["u"] if isinstance(row, dict) else row[2]
                    last = row["last"] if isinstance(row, dict) else row[3]
                    regions[name] = {
                        "events": count or 0,
                        "users": users or 0,
                        "last_event": last,
                    }
                    total += count or 0
                continue
            row = db.execute(
                "SELECT COUNT(*) AS c, COUNT(DISTINCT username) AS u, "
                "MAX(timestamp_utc) AS last FROM events"
            ).fetchone()
            count = row["c"] if isinstance(row, dict) else (row[0] if row else 0)
            users = row["u"] if isinstance(row, dict) else (row[1] if row else 0)
            last = row["last"] if isinstance(row, dict) else (row[2] if row else None)
            regions[region] = {"events": count or 0, "users": users or 0, "last_event": last}
            total += count or 0
        except Exception as e:
            logger.debug("Region status query failed for %s: %s", region, e)
    return {"regions": regions, "total_events": total}


@app.route("/api/status")
def api_status():
    """Get current collector status."""
    try:
        payload = dict(read_status_file(STATUS_FILE))
    except Exception:
        logger.warning("Failed to read collector status file")
        payload = {"status": "unknown", "message": "No collector status available"}
    payload.update(_region_status_summary())
    return jsonify(payload)


@app.route("/api/briefing")
def api_briefing():
    """Get a high-signal cross-region intelligence briefing."""
    from briefing import build_briefing, open_briefing_dbs

    hours = max(1, request.args.get("hours", 24, type=int))
    top_users = max(1, request.args.get("top_users", 5, type=int))
    risk_users = max(1, request.args.get("risk_users", 3, type=int))
    dbs = open_briefing_dbs(_PROJECT_ROOT, _load_web_config())
    briefing = build_briefing(
        dbs,
        status_path=STATUS_FILE,
        recent_hours=hours,
        top_users=top_users,
        risk_users=risk_users,
    )
    for _, db in dbs:
        try:
            db.close()
        except Exception:
            pass
    return jsonify(briefing)


@app.route("/api/recent-activity")
def api_recent_activity():
    """Get most recent events for activity feed from all databases."""
    all_events = []

    for region, db in get_all_dbs():
        try:
            limit_sql, limit_params = _db_limit(db, 20)
            rows = db.execute(
                """
                SELECT id, username, latitude, longitude,
                       timestamp_utc, report_type, subtype,
                       grid_cell
                FROM events
                ORDER BY id DESC
                """
                + limit_sql,
                limit_params,
            ).fetchall()

            for row in rows:
                evt_region = row.get("region", region) if region == "all" else region
                all_events.append(
                    {
                        "id": f"{evt_region}_{row['id']}",
                        "username": row["username"],
                        "latitude": row["latitude"],
                        "longitude": row["longitude"],
                        "timestamp": row["timestamp_utc"],
                        "type": row["report_type"],
                        "subtype": row["subtype"],
                        "grid_cell": row["grid_cell"] if "grid_cell" in row.keys() else None,
                        "region": evt_region,
                    }
                )

        except Exception as e:
            print(f"Recent activity error for {region}: {e}")

    # Sort by timestamp and return most recent
    all_events.sort(key=lambda x: x["timestamp"] or "", reverse=True)
    return jsonify(all_events[:50])


def broadcast_event(event_data):
    """Broadcast an event to all connected SSE clients."""
    with event_queues_lock:
        for q in event_queues:
            try:
                q.put_nowait(event_data)
            except queue.Full:
                pass


def status_monitor_thread():
    """Monitor status file and broadcast updates."""
    last_mtime = 0
    last_event_ids = {}  # Track per-region

    # Prime with the current max ids so a server restart does not replay the
    # whole backlog as "live" events (or fill the anomaly feed with them).
    for region, db in get_all_dbs():
        try:
            row = db.execute("SELECT MAX(id) AS max_id FROM events").fetchone()
            max_id = row["max_id"] if isinstance(row, dict) else (row[0] if row else None)
            if max_id:
                last_event_ids[region] = int(max_id)
        except Exception:
            logger.debug("Could not prime event id for %s", region)

    while True:
        try:
            # Check for status file updates
            if os.path.exists(STATUS_FILE):
                mtime = os.path.getmtime(STATUS_FILE)
                if mtime > last_mtime:
                    last_mtime = mtime
                    with open(STATUS_FILE, "r") as f:
                        status = json.load(f)
                    status["type"] = "status"
                    broadcast_event(status)

            # Check for new database events in all regions
            for region, db in get_all_dbs():
                try:
                    row = db.execute("SELECT MAX(id) as max_id FROM events").fetchone()
                    if row and row["max_id"]:
                        current_max = row["max_id"]
                        last_id = last_event_ids.get(region, 0)

                        if current_max > last_id:
                            # Get new events
                            limit_sql, limit_params = _db_limit(db, 20)
                            new_events = db.execute(
                                """
                                SELECT id, username, latitude, longitude, timestamp_utc,
                                       report_type, subtype, grid_cell
                                FROM events WHERE id > ? ORDER BY id ASC
                            """
                                + limit_sql,
                                (last_id, *limit_params),
                            ).fetchall()

                            batch_for_anomaly = []
                            for event_row in new_events:
                                ev = {
                                    "id": f"{region}_{event_row['id']}",
                                    "username": event_row["username"],
                                    "latitude": event_row["latitude"],
                                    "longitude": event_row["longitude"],
                                    "timestamp": event_row["timestamp_utc"],
                                    "report_type": event_row["report_type"],
                                    "subtype": event_row["subtype"],
                                    "grid_cell": event_row["grid_cell"]
                                    if "grid_cell" in event_row.keys()
                                    else None,
                                    "region": region,
                                }
                                # Convert timestamp to timestamp_ms for anomaly detection
                                try:
                                    from datetime import datetime

                                    _dt = datetime.fromisoformat(event_row["timestamp_utc"])
                                    ev["timestamp_ms"] = int(_dt.timestamp() * 1000)
                                except Exception:
                                    pass
                                event_data = {"type": "new_event", "event": ev}
                                broadcast_event(event_data)
                                batch_for_anomaly.append(ev)

                            # Run anomaly detection on the new batch
                            try:
                                anomaly_alerts = _anomaly_feed.check_batch(batch_for_anomaly)
                                for alert in anomaly_alerts:
                                    broadcast_event({"type": "anomaly", "alert": alert})
                            except Exception:
                                logger.debug("Anomaly feed error for %s", region)

                            last_event_ids[region] = current_max
                except Exception:
                    logger.debug("Error monitoring region %s", region)

        except Exception:
            logger.debug("Error in status monitor cycle")

        time.sleep(2)  # Check every 2 seconds


_monitor_started = False


def _ensure_monitor_started():
    global _monitor_started
    if not _monitor_started:
        _monitor_started = True
        monitor_thread = threading.Thread(target=status_monitor_thread, daemon=True)
        monitor_thread.start()


_stats_warmup_done = False


@app.before_request
def _start_monitor():
    global _stats_warmup_done
    _ensure_monitor_started()
    if not _stats_warmup_done:
        _stats_warmup_done = True
        threading.Thread(target=_warm_stats_cache, daemon=True).start()


# === Intelligence API endpoints ===


@app.route("/api/intel/user/<username>")
def api_intel_user(username):
    """Get full intelligence profile for a user."""
    try:
        config = _load_web_config()
    except Exception:
        config = {}
    if config.get("database_type") != "oracle":
        return jsonify({"error": "Intelligence requires Oracle backend"}), 400

    from database_oracle import Database as OracleDatabase

    db = OracleDatabase(config["oracle_dsn"], config.get("oracle_schema", "waze"))

    # Get behavioral vector data
    row = db.execute(
        "SELECT username, region, event_count, centroid_lat, centroid_lon, "
        "geo_spread_km, hour_histogram, dow_histogram, type_distribution, "
        "cadence_stats, dossier FROM user_behavioral_vectors WHERE username = ?",
        (username,),
    ).fetchone()
    if not row:
        db.close()
        return jsonify({"error": "User not found in intelligence database"}), 404

    profile = dict(row)

    # Get routines
    routines = db.execute(
        "SELECT routine_type, latitude, longitude, confidence, evidence_count "
        "FROM user_routines WHERE username = ?",
        (username,),
    ).fetchall()
    profile["routines"] = [dict(r) for r in routines]

    # Get co-occurrence partners
    coocs = db.execute(
        "SELECT user_a, user_b, co_count, avg_distance_m "
        "FROM user_co_occurrences "
        "WHERE user_a = ? OR user_b = ? "
        "ORDER BY co_count DESC FETCH FIRST 10 ROWS ONLY",
        (username, username),
    ).fetchall()
    profile["co_occurrences"] = [
        {
            "partner": r["user_b"] if r["user_a"] == username else r["user_a"],
            "co_count": r["co_count"],
            "avg_distance_m": r["avg_distance_m"],
        }
        for r in coocs
    ]

    db.close()
    return jsonify(profile)


@app.route("/api/intel/correlations")
def api_intel_correlations():
    """Get top identity correlations."""
    try:
        config = _load_web_config()
    except Exception:
        config = {}
    if config.get("database_type") != "oracle":
        return jsonify({"error": "Intelligence requires Oracle backend"}), 400

    limit = request.args.get("limit", 20, type=int)
    from database_oracle import Database as OracleDatabase

    db = OracleDatabase(config["oracle_dsn"], config.get("oracle_schema", "waze"))

    results = db.execute(
        "SELECT user_a, user_b, vector_similarity, graph_score, "
        "combined_score, correlation_type, explanation "
        "FROM identity_correlations "
        "ORDER BY combined_score DESC "
        "FETCH FIRST ? ROWS ONLY",
        (limit,),
    ).fetchall()
    db.close()
    return jsonify([dict(r) for r in results])


@app.route("/api/intel/convoys")
def api_intel_convoys():
    """Get convoy pairs."""
    try:
        config = _load_web_config()
    except Exception:
        config = {}
    if config.get("database_type") != "oracle":
        return jsonify({"error": "Intelligence requires Oracle backend"}), 400

    min_count = request.args.get("min_count", 5, type=int)
    from database_oracle import Database as OracleDatabase

    db = OracleDatabase(config["oracle_dsn"], config.get("oracle_schema", "waze"))

    results = db.execute(
        "SELECT user_a, user_b, co_count, avg_distance_m, avg_time_gap_s "
        "FROM user_co_occurrences "
        "WHERE co_count >= ? "
        "ORDER BY co_count DESC "
        "FETCH FIRST 50 ROWS ONLY",
        (min_count,),
    ).fetchall()
    db.close()
    return jsonify([dict(r) for r in results])


# === Trip Reconstruction API endpoints ===


@app.route("/api/trips/<username>")
def api_trips(username):
    """Get reconstructed trips for a user."""
    since = request.args.get("since")  # e.g. "7d", "24h"
    limit = request.args.get("limit", 50, type=int)
    classify = request.args.get("classify", "true").lower() == "true"

    match = resolve_user_match(username)
    if not match:
        return jsonify({"error": "No events found", "trips": []}), 404

    cursor = match["db"].execute(
        "SELECT latitude, longitude, timestamp_ms, report_type "
        "FROM events WHERE username = ? ORDER BY timestamp_ms",
        (username,),
    )
    events = []
    for row in cursor.fetchall():
        if isinstance(row, dict):
            events.append(row)
        else:
            events.append(
                {
                    "latitude": row[0],
                    "longitude": row[1],
                    "timestamp_ms": row[2],
                    "report_type": row[3],
                }
            )

    if since:
        cutoff_ms = _parse_since_to_ms(since)
        events = [e for e in events if e["timestamp_ms"] >= cutoff_ms]

    if not events:
        return jsonify({"error": "No events found", "trips": []}), 404

    from trip_reconstruction import get_trip_summary, reconstruct_trips

    routines = None
    if classify:
        try:
            from intel_routines import infer_routines

            routines = infer_routines(events)
        except Exception:
            pass

    trips = reconstruct_trips(events, username, routines=routines)

    return jsonify(
        {
            "username": username,
            "region": match["region"],
            "trips": [t.to_dict() for t in trips[:limit]],
            "summary": get_trip_summary(trips),
        }
    )


# === Privacy Score API endpoints ===


def _sqlite_correlations(username: str, db, threshold: float = 0.80) -> list[dict[str, Any]]:
    """Find users with a similar weekly rhythm in the same SQLite database."""
    try:
        from temporal_fingerprint import build_user_fingerprints, find_rhythm_matches

        rows = db.execute(
            "SELECT username, timestamp_ms FROM events WHERE username != 'anonymous'"
        ).fetchall()
        fingerprints = build_user_fingerprints([dict(r) for r in rows])
        if username not in fingerprints:
            return []
        matches = find_rhythm_matches(username, fingerprints, threshold=threshold)
        return [
            {
                "user_a": username,
                "user_b": match["username"],
                "combined_score": round(match["similarity"], 4),
                "correlation_type": "SIMILAR_ROUTINE",
            }
            for match in matches[:10]
        ]
    except Exception as e:
        logger.debug("SQLite correlation scan failed for %s: %s", username, e)
        return []


@app.route("/api/privacy-score/<username>")
def api_privacy_score(username):
    """Get full privacy risk score breakdown for a user."""
    match = resolve_user_match(username)
    if not match:
        return jsonify({"error": "User not found"}), 404

    db = match["db"]
    cursor = db.execute(
        "SELECT latitude, longitude, timestamp_ms, report_type "
        "FROM events WHERE username = ? ORDER BY timestamp_ms",
        (username,),
    )
    events = []
    for row in cursor.fetchall():
        if isinstance(row, dict):
            events.append(row)
        else:
            events.append(
                {
                    "latitude": row[0],
                    "longitude": row[1],
                    "timestamp_ms": row[2],
                    "report_type": row[3],
                }
            )

    if not events:
        return jsonify({"error": "User not found"}), 404

    from privacy_score import compute_privacy_score

    routines = None
    try:
        from intel_routines import infer_routines

        routines = infer_routines(events)
    except Exception:
        pass

    correlations = None
    try:
        config = _load_web_config()
        if config.get("database_type") == "oracle":
            corr_cursor = db.execute(
                "SELECT user_a, user_b, combined_score, correlation_type "
                "FROM identity_correlations "
                "WHERE user_a = ? OR user_b = ? "
                "ORDER BY combined_score DESC FETCH FIRST 10 ROWS ONLY",
                (username, username),
            )
            correlations = []
            for r in corr_cursor.fetchall():
                if isinstance(r, dict):
                    correlations.append(r)
                else:
                    correlations.append(
                        {
                            "user_a": r[0],
                            "user_b": r[1],
                            "combined_score": r[2],
                            "correlation_type": r[3],
                        }
                    )
    except Exception:
        pass
    if correlations is None:
        correlations = _sqlite_correlations(username, db)

    result = compute_privacy_score(
        events=events,
        routines=routines,
        correlations=correlations,
    )
    result["username"] = username
    result["event_count"] = len(events)
    result["region"] = match["region"]
    result["routines"] = routines or {}
    return jsonify(result)


@app.route("/api/privacy-score/leaderboard")
def api_privacy_leaderboard():
    """Get top users by privacy risk score."""
    limit = request.args.get("limit", 20, type=int)

    try:
        config = _load_web_config()
    except Exception:
        config = {}

    # Try to read from cached scores in Oracle
    if config.get("database_type") == "oracle":
        try:
            from database_oracle import Database as OracleDatabase

            db = OracleDatabase(config["oracle_dsn"], config.get("oracle_schema", "waze"))
            cursor = db.execute(
                "SELECT username, overall_score, risk_level, "
                "home_exposure, work_exposure, schedule_score, "
                "route_score, identity_score, trackability_score "
                "FROM privacy_scores ORDER BY overall_score DESC "
                "FETCH FIRST ? ROWS ONLY",
                (limit,),
            )
            results = [dict(r) for r in cursor.fetchall()]
            db.close()
            if results:
                return jsonify(results)
        except Exception:
            pass

    # No cached Oracle scores: compute on demand from the stored events.
    results = _compute_privacy_leaderboard(limit)
    return jsonify(results)


@app.route("/api/alerts")
def api_alerts():
    """Generate system alerts from recent data patterns."""
    alerts = []
    now = datetime.now(timezone.utc)
    one_hour_ago = now - timedelta(hours=1)

    for region, db in get_all_dbs():
        try:
            row = db.execute(
                "SELECT COUNT(*) as c FROM events WHERE timestamp_utc > ?",
                (one_hour_ago.isoformat(),),
            ).fetchone()
            count = row["c"] if isinstance(row, dict) else (row[0] if row else 0)

            if count > 100:
                severity = "high" if count > 500 else "medium"
                alerts.append(
                    {
                        "type": "spike",
                        "severity": severity,
                        "message": f"Activity spike in {region}: {count} events in last hour",
                        "region": region,
                        "timestamp": now.isoformat(),
                    }
                )

            new_users = db.execute(
                "SELECT COUNT(DISTINCT username) as c FROM events "
                "WHERE timestamp_utc > ? AND username != 'anonymous'",
                (one_hour_ago.isoformat(),),
            ).fetchone()
            nu_count = (
                new_users["c"]
                if isinstance(new_users, dict)
                else (new_users[0] if new_users else 0)
            )
            if nu_count > 20:
                alerts.append(
                    {
                        "type": "users",
                        "severity": "info",
                        "message": f"{nu_count} active users in {region} (last hour)",
                        "region": region,
                        "timestamp": now.isoformat(),
                    }
                )
        except Exception:
            pass

    # Data freshness: make an idle collector visible instead of silent.
    if not app.config.get("TESTING"):
        try:
            from analysis import get_stats

            latest = None
            for _region, db in get_all_dbs():
                try:
                    stats = get_stats(db)
                    if stats.get("last_event") and (latest is None or stats["last_event"] > latest):
                        latest = stats["last_event"]
                except Exception:
                    continue
            if latest:
                age_hours = (
                    now - datetime.fromisoformat(latest.replace("Z", "+00:00"))
                ).total_seconds() / 3600
                if age_hours > 24:
                    alerts.append(
                        {
                            "type": "freshness",
                            "severity": "info",
                            "message": (
                                f"Collector idle — newest event is {age_hours / 24:.1f} days old"
                            ),
                            "timestamp": now.isoformat(),
                        }
                    )

            # Surface the highest-scoring behavioral outliers from stored data.
            for anomaly in _compute_historical_anomalies(5)[:3]:
                score = float(anomaly.get("score", 0))
                alerts.append(
                    {
                        "type": "anomaly",
                        "severity": "high" if score >= 70 else "medium",
                        "message": (
                            f"{anomaly['username']}: {anomaly['anomaly_type']} anomaly "
                            f"({score:.0f}) — {anomaly.get('detail', '')}"
                        ),
                        "region": anomaly.get("region"),
                        "timestamp": anomaly.get("timestamp") or now.isoformat(),
                    }
                )
        except Exception as e:
            logger.debug("Alert enrichment failed: %s", e)

    severity_order = {"high": 0, "medium": 1, "info": 2}
    alerts.sort(key=lambda a: severity_order.get(a["severity"], 3))
    return jsonify(alerts[:20])


@app.route("/api/grid-cells")
def api_grid_cells():
    """Return bounding boxes of all configured grid cells."""
    cells = []
    for config_file in (
        "config_europe.yaml",
        "config_americas.yaml",
        "config_asia.yaml",
        "config_oceania.yaml",
        "config_africa.yaml",
    ):
        path = os.path.join(_PROJECT_ROOT, config_file)
        if os.path.exists(path):
            with open(path) as f:
                cfg = yaml.safe_load(f)
            for cell in cfg.get("grid_cells", []):
                cells.append(
                    {
                        "north": cell.get("lat_top", cell.get("north")),
                        "south": cell.get("lat_bottom", cell.get("south")),
                        "east": cell.get("lon_right", cell.get("east")),
                        "west": cell.get("lon_left", cell.get("west")),
                        "priority": cell.get("priority", 3),
                    }
                )
    return jsonify(cells)


@app.route("/api/timeline")
def api_timeline():
    """Return event counts bucketed by time for timeline visualization."""
    hours = request.args.get("hours", 24, type=int)
    buckets_count = request.args.get("buckets", 48, type=int)

    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=hours)
    bucket_size = timedelta(hours=hours) / buckets_count

    result = []
    for i in range(buckets_count):
        bucket_start = start + bucket_size * i
        bucket_end = bucket_start + bucket_size
        count = 0
        for region, db in get_all_dbs():
            try:
                row = db.execute(
                    "SELECT COUNT(*) as c FROM events WHERE timestamp_utc BETWEEN ? AND ?",
                    (bucket_start.isoformat(), bucket_end.isoformat()),
                ).fetchone()
                if row:
                    count += row["c"] if isinstance(row, dict) else row[0]
            except Exception:
                pass
        result.append(
            {
                "label": bucket_start.strftime("%H:%M"),
                "count": count,
                "start": bucket_start.isoformat(),
            }
        )
    return jsonify({"buckets": result, "hours": hours})


# ---------------------------------------------------------------------------
# Social Graph endpoints
# ---------------------------------------------------------------------------


@app.route("/api/social-graph")
def api_social_graph():
    """Build and return the full social graph."""
    from social_graph import build_social_graph, detect_communities

    min_co = request.args.get("min_cooccurrences", 3, type=int)
    limit = min(request.args.get("limit", 5000, type=int), 10000)

    all_events = []
    for region, db in get_all_dbs():
        try:
            limit_sql, limit_params = _db_limit(db, limit)
            rows = db.execute(
                "SELECT username, latitude, longitude, timestamp_ms, report_type "
                "FROM events ORDER BY timestamp_ms DESC" + limit_sql,
                limit_params,
            ).fetchall()
            all_events.extend(dict(r) for r in rows)
        except Exception as e:
            logger.warning("Social graph query error for %s: %s", region, e)

    graph = build_social_graph(all_events, min_cooccurrences=min_co)
    communities = detect_communities(graph)
    for node in graph["nodes"]:
        node["community"] = communities.get(node["id"], 0)

    return jsonify(graph)


@app.route("/api/social-graph/<username>")
def api_social_graph_user(username):
    """Build and return ego network for a specific user."""
    from social_graph import build_social_graph, detect_communities, get_ego_network

    depth = min(request.args.get("depth", 2, type=int), 5)
    min_co = request.args.get("min_cooccurrences", 3, type=int)
    limit = min(request.args.get("limit", 5000, type=int), 10000)

    all_events = []
    for region, db in get_all_dbs():
        try:
            limit_sql, limit_params = _db_limit(db, limit)
            rows = db.execute(
                "SELECT username, latitude, longitude, timestamp_ms, report_type "
                "FROM events ORDER BY timestamp_ms DESC" + limit_sql,
                limit_params,
            ).fetchall()
            all_events.extend(dict(r) for r in rows)
        except Exception as e:
            logger.warning("Ego network query error for %s: %s", region, e)

    graph = build_social_graph(all_events, min_cooccurrences=min_co)
    ego = get_ego_network(graph, username, depth=depth)
    communities = detect_communities(graph)
    for node in ego["nodes"]:
        node["community"] = communities.get(node["id"], 0)

    return jsonify(ego)


# ---------------------------------------------------------------------------
# Encounter Prediction endpoints
# ---------------------------------------------------------------------------


@app.route("/api/encounters/<user_a>/<user_b>")
def api_encounters(user_a, user_b):
    """Predict encounter times/locations between two users."""
    from encounter_prediction import predict_encounters

    limit = min(request.args.get("limit", 5000, type=int), 10000)

    events_a = []
    events_b = []
    for region, db in get_all_dbs():
        try:
            for username, bucket in [(user_a, events_a), (user_b, events_b)]:
                limit_sql, limit_params = _db_limit(db, limit)
                rows = db.execute(
                    "SELECT username, latitude, longitude, timestamp_ms, report_type "
                    "FROM events WHERE username = ? ORDER BY timestamp_ms DESC" + limit_sql,
                    (username, *limit_params),
                ).fetchall()
                bucket.extend(dict(r) for r in rows)
        except Exception as e:
            logger.warning("Encounter query error for %s: %s", region, e)

    encounters = predict_encounters(events_a, events_b)
    return jsonify(encounters)


@app.route("/api/encounters/hotspots")
def api_encounter_hotspots():
    """Find top predicted encounter hotspots across all users."""
    from encounter_prediction import find_hotspot_encounters

    top_n = min(request.args.get("top_n", 20, type=int), 100)
    limit_per_user = min(request.args.get("limit", 1000, type=int), 5000)

    user_events = {}
    for region, db in get_all_dbs():
        try:
            limit_sql, limit_params = _db_limit(db, limit_per_user * 10)
            rows = db.execute(
                "SELECT username, latitude, longitude, timestamp_ms, report_type "
                "FROM events ORDER BY timestamp_ms DESC" + limit_sql,
                limit_params,
            ).fetchall()
            for row in rows:
                r = dict(row)
                user_events.setdefault(r["username"], []).append(r)
        except Exception as e:
            logger.warning("Hotspot query error for %s: %s", region, e)

    hotspots = find_hotspot_encounters(user_events, top_n=top_n)
    return jsonify(hotspots)


@app.route("/api/encounters/schedule")
def api_encounters_schedule():
    """Return encounter predictions grouped by day/hour for heatmap animation."""
    from encounter_prediction import find_hotspot_encounters

    day = request.args.get("day", type=int)  # 0=Mon, 6=Sun, None=all
    hour = request.args.get("hour", type=int)  # 0-23, None=all
    limit = min(request.args.get("limit", 500, type=int), 2000)

    user_events = {}
    for region, db in get_all_dbs():
        try:
            limit_sql, limit_params = _db_limit(db, limit * 10)
            rows = db.execute(
                "SELECT username, latitude, longitude, timestamp_ms, report_type "
                "FROM events ORDER BY timestamp_ms DESC" + limit_sql,
                limit_params,
            ).fetchall()
            for row in rows:
                r = dict(row)
                user_events.setdefault(r["username"], []).append(r)
        except Exception as e:
            logger.warning("Schedule query error for %s: %s", region, e)

    # Cap to top 100 users by event count to prevent O(N^2) explosion
    if len(user_events) > 100:
        top_users = sorted(user_events, key=lambda u: len(user_events[u]), reverse=True)[:100]
        user_events = {u: user_events[u] for u in top_users}

    hotspots = find_hotspot_encounters(user_events, top_n=limit)

    # Apply day/hour filters
    schedule = hotspots
    if day is not None:
        schedule = [h for h in schedule if h.get("day_of_week") == day]
    if hour is not None:
        schedule = [h for h in schedule if h.get("hour") == hour]

    return jsonify({"schedule": schedule[:limit]})


# ---------------------------------------------------------------------------
# Anomaly Feed endpoint
# ---------------------------------------------------------------------------


_HISTORICAL_CACHE_TTL = 120.0
_historical_anomaly_cache: dict[str, Any] = {"data": None, "expires": 0.0}
_privacy_leaderboard_cache: dict[str, Any] = {"data": None, "expires": 0.0}


def _anomaly_detail(anomaly: dict[str, Any]) -> str:
    """Human-readable one-line explanation for an anomaly record."""
    details = anomaly.get("details", {})
    kind = anomaly.get("type")
    if kind == "time":
        return (
            f"Reported at {details.get('hour', '?'):02d}:00 — "
            f"{details.get('z_score', 0):.1f}σ outside normal hours"
        )
    if kind == "location":
        return (
            f"{details.get('distance_km', 0):.1f} km from usual area "
            f"(spread {details.get('geo_spread_km', 0):.1f} km)"
        )
    if kind == "frequency":
        return (
            f"{details.get('direction', 'shift')} on {details.get('date', '?')}: "
            f"{details.get('event_count', 0)} vs baseline {details.get('baseline_mean', 0):.1f}/day"
        )
    return ""


def _anchor_event_for_anomaly(
    kind: str, details: dict[str, Any], events: list[dict[str, Any]]
) -> dict[str, Any]:
    """Return the event that triggered an anomaly (falls back to the latest)."""
    if kind == "time" and details.get("timestamp_ms") is not None:
        for ev in events:
            if ev["timestamp_ms"] == details["timestamp_ms"]:
                return ev
    if kind == "location":
        target_lat = details.get("latitude")
        target_lon = details.get("longitude")
        if target_lat is not None and target_lon is not None:
            for ev in events:
                if (
                    abs(float(ev["latitude"]) - float(target_lat)) < 1e-6
                    and abs(float(ev["longitude"]) - float(target_lon)) < 1e-6
                ):
                    return ev
    if kind == "frequency" and details.get("date"):
        target_date = details["date"]
        for ev in reversed(events):
            day = datetime.fromtimestamp(ev["timestamp_ms"] / 1000, tz=timezone.utc)
            if day.strftime("%Y-%m-%d") == target_date:
                return ev
    return events[-1]


def _compute_historical_anomalies(limit: int = 100) -> list[dict[str, Any]]:
    """Score users in stored events for anomalies when the live feed is idle.

    The streaming AnomalyFeed only populates while a collector is running.
    For static/demo datasets we derive alerts from the historical events so
    the dashboard still surfaces outliers.  Results are cached briefly.
    """
    now = time.time()
    cached = _historical_anomaly_cache["data"]
    if cached is not None and now < _historical_anomaly_cache["expires"]:
        return cached[:limit]

    from anomaly_detection import detect_anomalies

    best: dict[tuple[str, str], dict[str, Any]] = {}
    for region, db in get_all_dbs():
        try:
            limit_sql, limit_params = _db_limit(db, 150)
            users = db.execute(
                "SELECT username, COUNT(*) AS c FROM events "
                "WHERE username != 'anonymous' GROUP BY username "
                "HAVING COUNT(*) >= 8 ORDER BY COUNT(*) DESC" + limit_sql,
                limit_params,
            ).fetchall()
            for user_row in users:
                username = user_row["username"] if isinstance(user_row, dict) else user_row[0]
                rows = db.execute(
                    "SELECT username, latitude, longitude, timestamp_ms, report_type "
                    "FROM events WHERE username = ? ORDER BY timestamp_ms",
                    (username,),
                ).fetchall()
                events = [dict(r) for r in rows]
                if len(events) < 8:
                    continue
                result = detect_anomalies(events)
                for anom in result.get("anomalies", []):
                    score = float(anom.get("score", 0) or 0)
                    if score < 20:
                        continue
                    kind = anom.get("type", "unknown")
                    details = anom.get("details", {})
                    anchor = _anchor_event_for_anomaly(kind, details, events)
                    lat = details.get("latitude", anchor["latitude"])
                    lon = details.get("longitude", anchor["longitude"])
                    ts_ms = details.get("timestamp_ms") or anchor["timestamp_ms"]
                    record = {
                        "username": username,
                        "region": region,
                        "anomaly_type": kind,
                        "score": round(score, 2),
                        "timestamp": datetime.fromtimestamp(
                            ts_ms / 1000.0, tz=timezone.utc
                        ).isoformat(),
                        "geofence_name": None,
                        "lat": float(lat) if lat is not None else None,
                        "lon": float(lon) if lon is not None else None,
                        "detail": _anomaly_detail(anom),
                    }
                    key = (username, kind)
                    if key not in best or record["score"] > best[key]["score"]:
                        best[key] = record
        except Exception as e:
            logger.debug("Historical anomaly scan failed for %s: %s", region, e)

    ranked = sorted(best.values(), key=lambda a: a["score"], reverse=True)
    _historical_anomaly_cache["data"] = ranked
    _historical_anomaly_cache["expires"] = now + _HISTORICAL_CACHE_TTL
    return ranked[:limit]


def _compute_privacy_leaderboard(limit: int = 20) -> list[dict[str, Any]]:
    """Compute privacy risk scores on demand for the top reporting users."""
    now = time.time()
    cached = _privacy_leaderboard_cache["data"]
    if cached is not None and now < _privacy_leaderboard_cache["expires"]:
        return cached[:limit]

    from intel_routines import infer_routines
    from privacy_score import compute_privacy_score

    results: list[dict[str, Any]] = []
    for region, db in get_all_dbs():
        try:
            limit_sql, limit_params = _db_limit(db, 60)
            users = db.execute(
                "SELECT username, COUNT(*) AS c FROM events "
                "WHERE username != 'anonymous' GROUP BY username "
                "HAVING COUNT(*) >= 8 ORDER BY COUNT(*) DESC" + limit_sql,
                limit_params,
            ).fetchall()
            for user_row in users:
                username = user_row["username"] if isinstance(user_row, dict) else user_row[0]
                rows = db.execute(
                    "SELECT latitude, longitude, timestamp_ms, report_type "
                    "FROM events WHERE username = ? ORDER BY timestamp_ms",
                    (username,),
                ).fetchall()
                events = [dict(r) for r in rows]
                if len(events) < 8:
                    continue
                try:
                    routines = infer_routines(events)
                except Exception:
                    routines = None
                try:
                    correlations = _sqlite_correlations(username, db)
                except Exception:
                    correlations = None
                score = compute_privacy_score(
                    events=events, routines=routines, correlations=correlations
                )
                results.append(
                    {
                        "username": username,
                        "region": region,
                        "overall_score": score["overall_score"],
                        "risk_level": score["risk_level"],
                        "sub_scores": score["sub_scores"],
                        "event_count": len(events),
                    }
                )
        except Exception as e:
            logger.debug("Privacy leaderboard scan failed for %s: %s", region, e)

    results.sort(key=lambda r: r["overall_score"], reverse=True)
    _privacy_leaderboard_cache["data"] = results
    _privacy_leaderboard_cache["expires"] = now + _HISTORICAL_CACHE_TTL
    return results[:limit]


@app.route("/api/anomalies")
def api_anomalies():
    """Return recent anomaly alerts."""
    limit = min(request.args.get("limit", 100, type=int), 500)
    anomalies = list(_anomaly_feed.get_recent(limit))
    if not app.config.get("TESTING"):
        # Merge the streaming feed with the historical scan so the panel is
        # populated even when the collector is idle or only just started.
        seen = {(a.get("username"), a.get("anomaly_type")) for a in anomalies}
        for item in _compute_historical_anomalies(limit):
            key = (item.get("username"), item.get("anomaly_type"))
            if key not in seen:
                anomalies.append(item)
                seen.add(key)
        anomalies.sort(key=lambda a: a.get("score", 0), reverse=True)
        anomalies = anomalies[:limit]
    return jsonify({"anomalies": anomalies, "count": len(anomalies)})


# ---------------------------------------------------------------------------
# OSINT Report endpoint
# ---------------------------------------------------------------------------


@app.route("/api/report/<username>")
def api_report(username):
    """Generate comprehensive OSINT dossier for a user.

    Returns full HTML dossier by default, or JSON with ``?format=json``.
    """
    from dossier_builder import build_dossier, render_dossier_html

    fmt = request.args.get("format", "html")
    match = resolve_user_match(username)
    if not match:
        if fmt == "json":
            return jsonify({"error": "User not found", "username": username}), 404
        return Response(
            f"<h1>User not found</h1><p>No events recorded for {html_lib.escape(username)}.</p>",
            status=404,
            mimetype="text/html",
        )
    db = match["db"]
    include_narrative = request.args.get("narrative", "1") != "0"
    narrative_provider = request.args.get("narrative_provider") or None
    narrative_model = request.args.get("narrative_model") or None
    narrative_url = request.args.get("narrative_url") or None
    dossier = build_dossier(
        username,
        db,
        include_narrative=include_narrative,
        narrative_provider=narrative_provider,
        narrative_model=narrative_model,
        narrative_base_url=narrative_url,
    )
    dossier.setdefault("region", match["region"])
    if dossier.get("report"):
        dossier["report"].setdefault("region", match["region"])
    try:
        from demo_data import is_demo_dataset

        dossier["demo"] = is_demo_dataset(DATA_DIR)
    except Exception:
        dossier["demo"] = False

    if fmt == "json":
        return jsonify(dossier)

    html = render_dossier_html(dossier)
    return Response(html, mimetype="text/html")


# ---------------------------------------------------------------------------
# Geofence endpoints
# ---------------------------------------------------------------------------


@app.route("/api/geofences", methods=["GET"])
def api_list_geofences():
    """List all geofences."""
    from geofence import GeofenceManager

    db = get_db()
    mgr = GeofenceManager(db)
    fences = mgr.list_geofences()
    return jsonify(
        [
            {
                "geofence_id": gf.geofence_id,
                "name": gf.name,
                "geometry_type": gf.geometry_type,
                "center_lat": gf.center_lat,
                "center_lon": gf.center_lon,
                "radius_m": gf.radius_m,
                "polygon": gf.polygon,
                "tracked_users": gf.tracked_users,
                "created_at": gf.created_at,
            }
            for gf in fences
        ]
    )


@app.route("/api/geofences", methods=["POST"])
def api_create_geofence():
    """Create a new geofence."""
    from geofence import GeofenceManager

    data = request.get_json()
    if not data or "name" not in data or "geometry_type" not in data:
        return jsonify({"error": "name and geometry_type required"}), 400

    db = get_db()
    mgr = GeofenceManager(db)
    gf = mgr.create_geofence(
        name=data["name"],
        geometry_type=data["geometry_type"],
        center_lat=data.get("center_lat", 0),
        center_lon=data.get("center_lon", 0),
        radius_m=data.get("radius_m", 0),
        polygon=[tuple(p) for p in data.get("polygon", [])],
        tracked_users=data.get("tracked_users", []),
    )
    return jsonify(
        {
            "geofence_id": gf.geofence_id,
            "name": gf.name,
            "geometry_type": gf.geometry_type,
            "created_at": gf.created_at,
        }
    ), 201


@app.route("/api/geofences/<geofence_id>", methods=["DELETE"])
def api_delete_geofence(geofence_id):
    """Delete a geofence."""
    from geofence import GeofenceManager

    db = get_db()
    mgr = GeofenceManager(db)
    mgr.delete_geofence(geofence_id)
    return jsonify({"status": "deleted"})


@app.route("/api/geofence-alerts")
def api_geofence_alerts():
    """Get recent geofence alerts."""
    from geofence import GeofenceManager

    db = get_db()
    mgr = GeofenceManager(db)
    limit = min(request.args.get("limit", 50, type=int), 500)
    alerts = mgr.get_alert_history(limit=limit)
    return jsonify(alerts)


# ---------------------------------------------------------------------------
# Temporal Fingerprint endpoints
# ---------------------------------------------------------------------------


@app.route("/api/fingerprint/<username>")
def api_fingerprint(username):
    """Get 168-bin temporal fingerprint for a user."""
    from temporal_fingerprint import build_fingerprint

    limit = min(request.args.get("limit", 5000, type=int), 10000)
    all_events = []
    for region, db in get_all_dbs():
        try:
            limit_sql, limit_params = _db_limit(db, limit)
            rows = db.execute(
                "SELECT timestamp_ms FROM events WHERE username = ?" + limit_sql,
                (username, *limit_params),
            ).fetchall()
            all_events.extend(dict(r) for r in rows)
        except Exception as e:
            logger.warning("Fingerprint query error for %s: %s", region, e)

    fp = build_fingerprint(all_events)
    return jsonify({"username": username, "fingerprint": fp})


@app.route("/api/fingerprint/<username>/matches")
def api_fingerprint_matches(username):
    """Find users with similar weekly rhythm to the given user."""
    from temporal_fingerprint import build_fingerprint, find_rhythm_matches

    threshold = request.args.get("threshold", 0.85, type=float)
    limit = min(request.args.get("limit", 2000, type=int), 10000)

    user_events = {}
    for region, db in get_all_dbs():
        try:
            limit_sql, limit_params = _db_limit(db, limit)
            rows = db.execute(
                "SELECT username, timestamp_ms FROM events ORDER BY timestamp_ms DESC" + limit_sql,
                limit_params,
            ).fetchall()
            for row in rows:
                r = dict(row)
                user_events.setdefault(r["username"], []).append(r)
        except Exception as e:
            logger.warning("Fingerprint matches error for %s: %s", region, e)

    all_fps = {u: build_fingerprint(evts) for u, evts in user_events.items()}
    matches = find_rhythm_matches(username, all_fps, threshold=threshold)
    return jsonify(matches)


def _parse_since_to_ms(since_str):
    """Parse '7d' or '24h' into a cutoff timestamp in ms."""
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    try:
        value = int(since_str[:-1])
    except (ValueError, IndexError):
        return now_ms
    unit = since_str[-1].lower()
    if unit == "d":
        return now_ms - value * 86_400_000
    elif unit == "h":
        return now_ms - value * 3_600_000
    return now_ms


if __name__ == "__main__":
    try:
        _cfg = _load_web_config()
        if _cfg.get("database_type") == "oracle":
            print(f"Database: Oracle ({_cfg.get('oracle_dsn', 'N/A').split('@')[1]})")
        else:
            print(f"Database: {DB_PATH}")
    except Exception:
        print(f"Database: {DB_PATH}")
    print("Starting server at http://localhost:5000")
    # Warm stats cache in background so first request is fast
    threading.Thread(target=_warm_stats_cache, daemon=True).start()
    debug = os.getenv("FLASK_DEBUG", "").lower() in ("1", "true")
    app.run(
        debug=debug,
        host=os.environ.get("WAZE_WEB_HOST", "127.0.0.1"),
        port=5000,
        threaded=True,
    )
