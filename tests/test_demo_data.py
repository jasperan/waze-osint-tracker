"""Tests for the deterministic demo dataset generator."""

from datetime import datetime, timezone

from database import Database
from demo_data import (
    CITIES,
    clear_demo_databases,
    generate_demo_events,
    is_demo_dataset,
    seed_demo_databases,
)

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)


def test_generate_demo_events_is_deterministic():
    first = generate_demo_events(seed=42, days=5, now=NOW)
    second = generate_demo_events(seed=42, days=5, now=NOW)
    assert first == second


def test_generate_demo_events_covers_all_regions_and_types():
    events = generate_demo_events(seed=1337, days=5, now=NOW)
    assert set(events) == {"europe", "americas", "asia", "oceania", "africa"}

    all_events = [event for region_events in events.values() for event in region_events]
    assert len(all_events) > 100
    assert {event["report_type"] for event in all_events} == {
        "POLICE",
        "JAM",
        "HAZARD",
        "ACCIDENT",
        "ROAD_CLOSED",
    }
    for event in all_events:
        assert -90 <= event["latitude"] <= 90
        assert -180 <= event["longitude"] <= 180
        assert event["username"]
        assert event["timestamp_ms"] <= int(NOW.timestamp() * 1000)
        assert event["grid_cell"]


def test_generate_demo_events_has_no_future_events():
    events = generate_demo_events(seed=7, days=3, now=NOW)
    cutoff = int(NOW.timestamp() * 1000)
    for region_events in events.values():
        for event in region_events:
            assert event["timestamp_ms"] <= cutoff


def test_cities_span_five_regions():
    assert {city.region for city in CITIES} == {
        "europe",
        "americas",
        "asia",
        "oceania",
        "africa",
    }


def test_seed_demo_databases_writes_databases_and_status(tmp_path):
    summary = seed_demo_databases(tmp_path, seed=11, days=3, now=NOW, reset=True)

    assert summary["total_events"] > 0
    assert summary["total_users"] > 0
    assert (tmp_path / "collector_status.json").exists()
    assert is_demo_dataset(tmp_path) is True

    for region, stats in summary["regions"].items():
        db_path = tmp_path / f"waze_{region}.db"
        assert db_path.exists()
        db = Database(str(db_path))
        try:
            row = db.execute("SELECT COUNT(*) AS c FROM events").fetchone()
            assert row["c"] == stats["events"]
        finally:
            db.close()


def test_seed_demo_databases_reset_avoids_duplicates(tmp_path):
    first = seed_demo_databases(tmp_path, seed=11, days=3, now=NOW, reset=True)
    second = seed_demo_databases(tmp_path, seed=11, days=3, now=NOW, reset=True)
    assert first["total_events"] == second["total_events"]


def test_clear_demo_databases_removes_files(tmp_path):
    seed_demo_databases(tmp_path, seed=11, days=2, now=NOW, reset=True)
    removed = clear_demo_databases(tmp_path)
    assert removed
    assert not is_demo_dataset(tmp_path)
    assert not any(tmp_path.glob("waze_*.db"))


def test_routine_anchors_make_home_and_work_inferrable():
    from intel_routines import infer_routines

    events = generate_demo_events(seed=1337, days=14, now=NOW)
    all_events = [event for region_events in events.values() for event in region_events]

    by_user = {}
    for event in all_events:
        by_user.setdefault(event["username"], []).append(event)

    inferred = 0
    for user_events in by_user.values():
        if len(user_events) < 10:
            continue
        routines = infer_routines(user_events)
        if "HOME" in routines or "WORK" in routines:
            inferred += 1

    assert inferred > 0


def test_demo_usernames_city_tags_match_city():
    from demo_data import CITY_TAGS

    events = generate_demo_events(seed=1337, days=2, now=NOW)
    # Map each event's grid_cell (city slug) back to usernames
    for region_events in events.values():
        for event in region_events:
            cell = event["grid_cell"]
            for city, tag in CITY_TAGS.items():
                if city.lower().replace(" ", "_") == cell:
                    username = event["username"]
                    # If the handle carries a city tag, it must match this city
                    for suffix_tag in set(CITY_TAGS.values()):
                        if username.endswith("_" + suffix_tag):
                            assert suffix_tag == tag, (
                                f"{username} tagged {suffix_tag} but reports in {city}"
                            )
                    break


def test_demo_events_deterministic_across_processes():
    import subprocess
    import sys

    code = (
        "from datetime import datetime, timezone;"
        "from demo_data import generate_demo_events;"
        "e=generate_demo_events(seed=5, days=2, now=datetime(2026,1,15,12,tzinfo=timezone.utc));"
        "print(sorted(x['event_hash'] for xs in e.values() for x in xs)[:3])"
    )
    first = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    second = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert first.stdout == second.stdout
