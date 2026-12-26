# analysis.py
from typing import Any, Dict, List, Optional


def _limit_clause(db, limit: int) -> tuple[str, tuple[int, ...]]:
    if hasattr(db, "db_type") and db.db_type == "oracle":
        return " FETCH FIRST :1 ROWS ONLY", (limit,)
    return " LIMIT ?", (limit,)


def _row_first(row) -> Any:
    """Read the first column from a sqlite3.Row or an Oracle dict row."""
    if row is None:
        return 0
    if isinstance(row, dict):
        return next(iter(row.values()), 0)
    return row[0]


def get_stats(db) -> Dict[str, Any]:
    """Get summary statistics from the database."""
    total = _row_first(db.execute("SELECT COUNT(*) FROM events").fetchone())
    unique_users = _row_first(db.execute("SELECT COUNT(DISTINCT username) FROM events").fetchone())

    # By type
    type_rows = db.execute(
        "SELECT report_type, COUNT(*) as count FROM events GROUP BY report_type"
    ).fetchall()
    by_type = {row["report_type"]: row["count"] for row in type_rows}

    # Time range
    time_range = db.execute(
        "SELECT MIN(timestamp_utc) as first, MAX(timestamp_utc) as last FROM events"
    ).fetchone()

    return {
        "total_events": total,
        "unique_users": unique_users,
        "by_type": by_type,
        "first_event": time_range["first"],
        "last_event": time_range["last"],
    }


def get_recent_events(db, limit: int = 20) -> List[Dict[str, Any]]:
    """Get most recent events."""
    limit_sql, params = _limit_clause(db, limit)
    rows = db.execute(
        f"SELECT * FROM events ORDER BY timestamp_ms DESC{limit_sql}", params
    ).fetchall()
    return [dict(row) for row in rows]


def get_user_events(db, username: str) -> List[Dict[str, Any]]:
    """Get all events from a specific user."""
    rows = db.execute(
        "SELECT * FROM events WHERE username = ? ORDER BY timestamp_ms", (username,)
    ).fetchall()
    return [dict(row) for row in rows]


def get_users_summary(db, limit: int = 50) -> List[Dict[str, Any]]:
    """Get summary of users with event counts."""
    limit_sql, params = _limit_clause(db, limit)
    rows = db.execute(
        f"""
        SELECT
            username,
            COUNT(*) as event_count,
            MIN(timestamp_utc) as first_seen,
            MAX(timestamp_utc) as last_seen
        FROM events
        GROUP BY username
        ORDER BY event_count DESC{limit_sql}
    """,
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def get_user_profile(db, username: str) -> Optional[Dict[str, Any]]:
    """Get detailed profile for a user."""
    events = get_user_events(db, username)
    if not events:
        return None

    # Basic stats
    event_count = len(events)
    first_seen = events[0]["timestamp_utc"]
    last_seen = events[-1]["timestamp_utc"]

    # Type breakdown
    type_counts = {}
    for e in events:
        t = e["report_type"]
        type_counts[t] = type_counts.get(t, 0) + 1

    # Location analysis (simple centroid)
    lats = [e["latitude"] for e in events]
    lons = [e["longitude"] for e in events]
    center_lat = sum(lats) / len(lats)
    center_lon = sum(lons) / len(lons)

    return {
        "username": username,
        "event_count": event_count,
        "first_seen": first_seen,
        "last_seen": last_seen,
        "type_breakdown": type_counts,
        "center_location": {"lat": center_lat, "lon": center_lon},
        "events": events,
    }
