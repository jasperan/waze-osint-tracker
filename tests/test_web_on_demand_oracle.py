"""Oracle-compatibility tests for on-demand web scans and helpers."""

from unittest.mock import patch


class _FakeCursor:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _FakeOracleDb:
    db_type = "oracle"

    def __init__(self, rows_by_sql=None):
        self.calls = []
        self.rows_by_sql = rows_by_sql or {}

    def execute(self, query, params=()):
        self.calls.append((query, params))
        for fragment, rows in self.rows_by_sql.items():
            if fragment in query:
                return _FakeCursor(rows)
        return _FakeCursor([])


def test_db_limit_uses_fetch_first_for_oracle():
    from web.app import _db_limit

    sql, params = _db_limit(_FakeOracleDb(), 25)
    assert sql.strip() == "FETCH FIRST ? ROWS ONLY"
    assert params == (25,)


def test_db_limit_uses_limit_for_sqlite():
    from database import Database
    from web.app import _db_limit

    db = Database(":memory:")
    try:
        sql, params = _db_limit(db, 25)
        assert sql.strip() == "LIMIT ?"
        assert params == (25,)
    finally:
        db.close()


def test_historical_anomalies_oracle_query_has_no_limit():
    import web.app as web_app

    oracle = _FakeOracleDb()
    web_app._historical_anomaly_cache["data"] = None
    with patch.object(web_app, "get_all_dbs", return_value=[("all", oracle)]):
        result = web_app._compute_historical_anomalies(10)
    assert result == []
    assert oracle.calls, "expected a users query"
    query, params = oracle.calls[0]
    assert "LIMIT" not in query.upper()
    assert "FETCH FIRST" in query.upper()
    assert params == (150,)


def test_historical_anomalies_reads_oracle_dict_rows():
    import web.app as web_app

    oracle = _FakeOracleDb({"GROUP BY": []})
    web_app._historical_anomaly_cache["data"] = None
    with patch.object(web_app, "get_all_dbs", return_value=[("all", oracle)]):
        web_app._compute_historical_anomalies(10)
    # No crash on dict rows; cache populated
    assert web_app._historical_anomaly_cache["data"] == []


def test_get_stats_accepts_oracle_dict_rows():
    from analysis import get_stats

    class _StatsOracle:
        db_type = "oracle"

        def execute(self, query, params=()):
            if "COUNT(DISTINCT" in query:
                return _FakeCursor([{"c": 7}])
            if "COUNT(*)" in query and "GROUP BY" not in query:
                return _FakeCursor([{"c": 42}])
            if "GROUP BY report_type" in query:
                return _FakeCursor([{"report_type": "POLICE", "count": 42}])
            return _FakeCursor([{"first": "2026-01-01", "last": "2026-01-02"}])

    stats = get_stats(_StatsOracle())
    assert stats["total_events"] == 42
    assert stats["unique_users"] == 7
    assert stats["by_type"] == {"POLICE": 42}
    assert stats["last_event"] == "2026-01-02"


def test_region_status_summary_groups_oracle_by_region():
    import web.app as web_app

    oracle = _FakeOracleDb(
        {
            "GROUP BY region": [
                {"region": "europe", "c": 10, "u": 3, "last": "2026-01-01T00:00:00+00:00"},
                {"region": "asia", "c": 5, "u": 2, "last": "2026-01-02T00:00:00+00:00"},
            ]
        }
    )
    with patch.object(web_app, "get_all_dbs", return_value=[("all", oracle)]):
        summary = web_app._region_status_summary()
    assert summary["total_events"] == 15
    assert summary["regions"]["europe"]["events"] == 10
    assert summary["regions"]["asia"]["users"] == 2
