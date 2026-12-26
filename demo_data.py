"""Deterministic synthetic Waze dataset for demos, screenshots, and offline evaluation.

The Waze live-map API is rate limited and occasionally blocks datacenter IPs.
This module generates a realistic multi-region dataset with:

* commuters who follow a home -> work corridor on a weekday schedule,
* night-owl reporters (time anomalies) and travellers (location anomalies),
* carpooling pairs whose reports co-occur in space and time (social graph edges),
* jams, police traps, hazards, accidents and closures with plausible subtypes.

Everything is seeded, so repeated runs produce identical databases and the
web UI, CLI, and intelligence modules can be exercised without network access.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Tuple

from collector import process_alert

# Subtypes Waze actually emits for each report type.
SUBTYPES: Dict[str, List[str]] = {
    "POLICE": ["POLICE_HIDING", "POLICE_CAR_SPEED_CAMERA", "POLICE_WITH_MOBILE_CAMERA"],
    "JAM": ["JAM_LIGHT_TRAFFIC", "JAM_MODERATE_TRAFFIC", "JAM_HEAVY_TRAFFIC"],
    "HAZARD": [
        "HAZARD_ON_ROAD",
        "HAZARD_ON_ROAD_POT_HOLE",
        "HAZARD_ON_ROAD_OBJECT",
        "HAZARD_WEATHER",
        "HAZARD_ON_ROAD_CONSTRUCTION",
    ],
    "ACCIDENT": ["ACCIDENT_MINOR", "ACCIDENT_MAJOR", "ACCIDENT_MAJOR_INJURY"],
    "ROAD_CLOSED": [
        "ROAD_CLOSED_CONSTRUCTION",
        "ROAD_CLOSED_EVENT",
        "ROAD_CLOSED_HAZARD",
        "ROAD_CLOSED_MAINTENANCE",
    ],
}

# Type mix differs by setting: commuters hit police traps and jams most often.
_TYPE_WEIGHTS: Dict[str, List[Tuple[str, float]]] = {
    "commute": [
        ("POLICE", 0.38),
        ("JAM", 0.34),
        ("HAZARD", 0.16),
        ("ACCIDENT", 0.08),
        ("ROAD_CLOSED", 0.04),
    ],
    "city": [
        ("JAM", 0.42),
        ("HAZARD", 0.22),
        ("ACCIDENT", 0.18),
        ("POLICE", 0.12),
        ("ROAD_CLOSED", 0.06),
    ],
    "night": [
        ("POLICE", 0.45),
        ("HAZARD", 0.25),
        ("ACCIDENT", 0.20),
        ("JAM", 0.05),
        ("ROAD_CLOSED", 0.05),
    ],
}


@dataclass(frozen=True)
class City:
    name: str
    country: str
    lat: float
    lon: float
    region: str
    street_names: Tuple[str, ...]


CITIES: Tuple[City, ...] = (
    # Europe
    City(
        "Madrid",
        "ES",
        40.4168,
        -3.7038,
        "europe",
        ("Gran Via", "Paseo de la Castellana", "Calle de Alcala", "M-30", "Calle de Atocha"),
    ),
    City(
        "Barcelona",
        "ES",
        41.3874,
        2.1686,
        "europe",
        ("La Rambla", "Avinguda Diagonal", "Gran Via de les Corts Catalanes", "Ronda Litoral"),
    ),
    City(
        "Paris",
        "FR",
        48.8566,
        2.3522,
        "europe",
        ("Rue de Rivoli", "Avenue des Champs-Elysees", "Boulevard Saint-Germain", "Peripherique"),
    ),
    City(
        "London",
        "GB",
        51.5074,
        -0.1278,
        "europe",
        ("Oxford Street", "Piccadilly", "The Strand", "M25", "Fleet Street"),
    ),
    City(
        "Berlin",
        "DE",
        52.5200,
        13.4050,
        "europe",
        ("Unter den Linden", "Friedrichstrasse", "Kurfuerstendamm", "A100"),
    ),
    City(
        "Rome",
        "IT",
        41.9028,
        12.4964,
        "europe",
        ("Via del Corso", "Via Nazionale", "Corso Vittorio Emanuele II", "GRA"),
    ),
    # Americas
    City(
        "New York",
        "US",
        40.7128,
        -74.0060,
        "americas",
        ("Broadway", "5th Avenue", "Lexington Avenue", "FDR Drive", "Canal Street"),
    ),
    City(
        "Los Angeles",
        "US",
        34.0522,
        -118.2437,
        "americas",
        ("Sunset Boulevard", "Wilshire Boulevard", "Interstate 405", "Hollywood Boulevard"),
    ),
    City(
        "Chicago",
        "US",
        41.8781,
        -87.6298,
        "americas",
        ("Michigan Avenue", "Lake Shore Drive", "Wacker Drive", "Interstate 90"),
    ),
    City(
        "Mexico City",
        "MX",
        19.4326,
        -99.1332,
        "americas",
        ("Paseo de la Reforma", "Avenida Insurgentes", "Eje Central", "Periferico"),
    ),
    City(
        "Sao Paulo",
        "BR",
        -23.5505,
        -46.6333,
        "americas",
        (
            "Avenida Paulista",
            "Marginal Tiete",
            "Avenida Brigadeiro Faria Lima",
            "Rodovia dos Imigrantes",
        ),
    ),
    City(
        "Buenos Aires",
        "AR",
        -34.6037,
        -58.3816,
        "americas",
        ("Avenida 9 de Julio", "Avenida Corrientes", "Avenida Santa Fe", "Autopista 25 de Mayo"),
    ),
    # Asia
    City(
        "Tokyo",
        "JP",
        35.6762,
        139.6503,
        "asia",
        ("Shinjuku-dori", "Meiji-dori", "Yasukuni-dori", "Shuto Expressway"),
    ),
    City(
        "Osaka",
        "JP",
        34.6937,
        135.5023,
        "asia",
        ("Midosuji", "Sakaisuji", "Hanshin Expressway", "Naniwasuji"),
    ),
    City(
        "Singapore",
        "SG",
        1.3521,
        103.8198,
        "asia",
        ("Orchard Road", "Marina Boulevard", "Bukit Timah Road", "Pan Island Expressway"),
    ),
    City(
        "Mumbai",
        "IN",
        19.0760,
        72.8777,
        "asia",
        ("Marine Drive", "Western Express Highway", "Linking Road", "Eastern Freeway"),
    ),
    City(
        "Bangkok",
        "TH",
        13.7563,
        100.5018,
        "asia",
        ("Sukhumvit Road", "Silom Road", "Rama IV Road", "Chaloem Maha Nakhon Expressway"),
    ),
    City(
        "Seoul",
        "KR",
        37.5665,
        126.9780,
        "asia",
        ("Sejong-daero", "Gangnam-daero", "Teheran-ro", "Gyeongbu Expressway"),
    ),
    # Oceania
    City(
        "Sydney",
        "AU",
        -33.8688,
        151.2093,
        "oceania",
        ("George Street", "Parramatta Road", "Anzac Parade", "M4 Motorway"),
    ),
    City(
        "Melbourne",
        "AU",
        -37.8136,
        144.9631,
        "oceania",
        ("Flinders Street", "Swanston Street", "CityLink", "West Gate Freeway"),
    ),
    City(
        "Brisbane",
        "AU",
        -27.4698,
        153.0251,
        "oceania",
        ("Queen Street", "Coronation Drive", "Pacific Motorway", "Story Bridge"),
    ),
    City(
        "Auckland",
        "NZ",
        -36.8485,
        174.7633,
        "oceania",
        ("Queen Street", "Great South Road", "Northern Motorway", "Tamaki Drive"),
    ),
    # Africa
    City(
        "Lagos",
        "NG",
        6.5244,
        3.3792,
        "africa",
        ("Third Mainland Bridge", "Lekki-Epe Expressway", "Ikorodu Road", "Ring Road"),
    ),
    City(
        "Nairobi",
        "KE",
        -1.2921,
        36.8219,
        "africa",
        ("Uhuru Highway", "Mombasa Road", "Ngong Road", "Waiyaki Way"),
    ),
    City(
        "Cairo",
        "EG",
        30.0444,
        31.2357,
        "africa",
        ("Tahrir Street", "Corniche El Nil", "6th of October Bridge", "Ring Road"),
    ),
    City(
        "Cape Town",
        "ZA",
        -33.9249,
        18.4241,
        "africa",
        ("Long Street", "Table Bay Boulevard", "N1", "Settlers Way"),
    ),
    City(
        "Johannesburg",
        "ZA",
        -26.2041,
        28.0473,
        "africa",
        ("M1", "Jan Smuts Avenue", "Main Street", "N3"),
    ),
)

# Approximate UTC offsets (winter/northern-hemisphere values; southern summer).
CITY_UTC_OFFSETS: Dict[str, float] = {
    "Madrid": 1,
    "Barcelona": 1,
    "Paris": 1,
    "London": 0,
    "Berlin": 1,
    "Rome": 1,
    "New York": -5,
    "Los Angeles": -8,
    "Chicago": -6,
    "Mexico City": -6,
    "Sao Paulo": -3,
    "Buenos Aires": -3,
    "Tokyo": 9,
    "Osaka": 9,
    "Singapore": 8,
    "Mumbai": 5.5,
    "Bangkok": 7,
    "Seoul": 9,
    "Sydney": 11,
    "Melbourne": 11,
    "Brisbane": 10,
    "Auckland": 13,
    "Lagos": 1,
    "Nairobi": 3,
    "Cairo": 2,
    "Cape Town": 2,
    "Johannesburg": 2,
}


# Name pools so generated usernames read like real Waze handles.
_FIRST_NAMES = (
    "ana",
    "carlos",
    "lucia",
    "david",
    "maria",
    "james",
    "emma",
    "oliver",
    "sophie",
    "luca",
    "yuki",
    "haruto",
    "aisha",
    "rahul",
    "priya",
    "minjun",
    "jiwoo",
    "fatima",
    "kwame",
    "thabo",
    "liam",
    "noah",
    "chloe",
    "mateo",
    "sofia",
    "amara",
    "nadia",
    "omar",
    "elena",
    "tomas",
)
_SUFFIXES = ("", "_", ".", "88", "92", "07", "13", "24")

# City-specific handle tags so a username never contradicts its home city.
CITY_TAGS: Dict[str, str] = {
    "Madrid": "mad",
    "Barcelona": "bcn",
    "Paris": "par",
    "London": "ldn",
    "Berlin": "ber",
    "Rome": "rom",
    "New York": "nyc",
    "Los Angeles": "la",
    "Chicago": "chi",
    "Mexico City": "mex",
    "Sao Paulo": "sp",
    "Buenos Aires": "ba",
    "Tokyo": "tyo",
    "Osaka": "osa",
    "Singapore": "sg",
    "Mumbai": "mum",
    "Bangkok": "bkk",
    "Seoul": "seo",
    "Sydney": "syd",
    "Melbourne": "mel",
    "Brisbane": "bne",
    "Auckland": "akl",
    "Lagos": "lag",
    "Nairobi": "nbi",
    "Cairo": "cai",
    "Cape Town": "cpt",
    "Johannesburg": "jhb",
}


@dataclass
class DemoUser:
    username: str
    city: City
    home: Tuple[float, float]
    work: Tuple[float, float]
    commute_hour: int
    commute_minute: int
    persona: str  # commuter | night | traveller | city
    activity: float  # multiplier for report frequency
    pair_with: str | None = None  # username of carpool partner


def _jitter(rng: random.Random, scale_deg: float = 0.012) -> Tuple[float, float]:
    return rng.uniform(-scale_deg, scale_deg), rng.uniform(-scale_deg, scale_deg)


def _lerp(a: Tuple[float, float], b: Tuple[float, float], t: float) -> Tuple[float, float]:
    return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t


def _build_users(rng: random.Random) -> List[DemoUser]:
    users: List[DemoUser] = []
    used: set[str] = set()
    for city in CITIES:
        city_slug = city.name.lower().replace(" ", "_")
        count = rng.randint(4, 6)
        city_users: List[DemoUser] = []
        for i in range(count):
            base = rng.choice(_FIRST_NAMES)
            if rng.random() < 0.55:
                suffix = "_" + CITY_TAGS.get(city.name, city_slug[:3])
            else:
                suffix = rng.choice(_SUFFIXES)
            username = f"{base}{suffix}"
            if username in used:
                username = f"{base}_{CITY_TAGS.get(city.name, city_slug[:3])}{rng.randint(2, 99)}"
            if username in used:
                username = f"{base}_{rng.randint(100, 999)}"
            used.add(username)
            hlat, hlon = _jitter(rng, 0.035)
            wlat, wlon = _jitter(rng, 0.02)
            persona = rng.choices(
                ["commuter", "city", "night", "traveller"],
                weights=[0.5, 0.25, 0.15, 0.10],
            )[0]
            user = DemoUser(
                username=username,
                city=city,
                home=(city.lat + hlat, city.lon + hlon),
                work=(city.lat + 0.01 + wlat, city.lon - 0.01 + wlon),
                commute_hour=rng.choice([7, 7, 8, 8, 9]),
                commute_minute=rng.choice([0, 10, 15, 20, 30, 40, 45]),
                persona=persona,
                activity=rng.uniform(0.7, 1.5),
            )
            city_users.append(user)

        # Two commuters per city share a corridor and schedule -> convoy edges.
        commuters = [u for u in city_users if u.persona == "commuter"]
        if len(commuters) >= 2:
            a, b = commuters[0], commuters[1]
            a.pair_with = b.username
            b.pair_with = a.username
            b.home = a.home
            b.work = a.work
            b.commute_hour = a.commute_hour
            b.commute_minute = a.commute_minute
        users.extend(city_users)
    return users


def _pick_type(rng: random.Random, context: str) -> Tuple[str, str]:
    types, weights = zip(*_TYPE_WEIGHTS[context])
    report_type = rng.choices(types, weights=weights)[0]
    return report_type, rng.choice(SUBTYPES[report_type])


def _make_event(
    rng: random.Random,
    user: DemoUser,
    when: datetime,
    lat: float,
    lon: float,
    context: str,
    street: str,
) -> Dict[str, Any]:
    report_type, subtype = _pick_type(rng, context)
    ts_ms = int(when.timestamp() * 1000)
    digest = hashlib.sha256(f"{user.username}:{ts_ms}:{lat}:{lon}".encode()).hexdigest()
    uuid = digest[:12]
    alert = {
        "uuid": uuid,
        "type": report_type,
        "subtype": subtype,
        "reportBy": user.username,
        "pubMillis": ts_ms,
        "reliability": rng.randint(3, 10),
        "confidence": rng.choice([0, 1, 1, 1]),
        "nThumbsUp": rng.randint(0, 18),
        "street": street,
        "city": user.city.name,
        "country": user.city.country,
        "location": {"x": round(lon, 6), "y": round(lat, 6)},
        "latitude": round(lat, 6),
        "longitude": round(lon, 6),
        "wazeData": f"world,{lon:.6f},{lat:.6f},{uuid}",
    }
    event = process_alert(alert, user.city.name.lower().replace(" ", "_"))
    # Round timestamps to the second so isoformat is stable across platforms.
    event["collected_at"] = (when + timedelta(seconds=rng.randint(20, 90))).isoformat()
    return event


def _route_points(
    rng: random.Random, start: Tuple[float, float], end: Tuple[float, float], n: int
) -> List[Tuple[float, float]]:
    pts = []
    for i in range(n):
        t = (i + 0.5) / n + rng.uniform(-0.08, 0.08)
        lat, lon = _lerp(start, end, min(max(t, 0.0), 1.0))
        dlat, dlon = _jitter(rng, 0.004)
        pts.append((lat + dlat, lon + dlon))
    return pts


def generate_demo_events(
    *,
    seed: int = 1337,
    days: int = 14,
    now: datetime | None = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Generate realistic events grouped by region name."""
    rng = random.Random(seed)
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)
    users = _build_users(rng)
    by_username = {u.username: u for u in users}
    events: Dict[str, List[Dict[str, Any]]] = {}

    for user in users:
        region_events = events.setdefault(user.city.region, [])
        streets = user.city.street_names
        # Generate the user's day in local time, then convert to UTC so
        # commuters in Tokyo and Los Angeles report at their own rush hours.
        tz_delta = timedelta(hours=CITY_UTC_OFFSETS.get(user.city.name, 0.0))
        local_now = now + tz_delta
        local_start_day = (local_now - timedelta(days=days - 1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )

        def to_utc(local_dt: datetime) -> datetime:
            return local_dt - tz_delta

        # Night owls and travellers report across a wider hour range.
        for day_offset in range(days):
            day = local_start_day + timedelta(days=day_offset)
            is_weekday = day.weekday() < 5
            day_events: List[Dict[str, Any]] = []

            if user.persona in ("commuter", "city") and is_weekday:
                for direction, hour in (
                    ("to_work", user.commute_hour),
                    ("to_home", user.commute_hour + 9),
                ):
                    if rng.random() > 0.55 * user.activity:
                        continue
                    base_minute = (
                        user.commute_minute
                        if direction == "to_work"
                        else (user.commute_minute + 17) % 60
                    )
                    trip_start = to_utc(day.replace(hour=hour, minute=base_minute))
                    src, dst = (
                        (user.home, user.work) if direction == "to_work" else (user.work, user.home)
                    )
                    n_reports = rng.randint(1, 3)
                    for lat, lon in _route_points(rng, src, dst, n_reports):
                        when = trip_start + timedelta(seconds=rng.randint(0, 2400))
                        if when > now:
                            continue
                        day_events.append(
                            _make_event(rng, user, when, lat, lon, "commute", rng.choice(streets))
                        )

            if user.persona == "night" or (user.persona == "commuter" and rng.random() < 0.15):
                for _ in range(rng.randint(1, 2)):
                    when = to_utc(
                        day.replace(
                            hour=rng.choice([22, 23, 0, 1, 2, 3]), minute=rng.randint(0, 59)
                        )
                    )
                    if when > now:
                        continue
                    dlat, dlon = _jitter(rng, 0.05)
                    day_events.append(
                        _make_event(
                            rng,
                            user,
                            when,
                            user.home[0] + dlat,
                            user.home[1] + dlon,
                            "night",
                            rng.choice(streets),
                        )
                    )

            # Routine anchors: occasional reports at the office (weekday work
            # hours) and near home (evening) make HOME/WORK inferable, the
            # same way real commuters leak their routine through traffic reports.
            if user.persona in ("commuter", "city"):
                if is_weekday and rng.random() < 0.45:
                    when = to_utc(day.replace(hour=rng.randint(10, 15), minute=rng.randint(0, 59)))
                    if when <= now:
                        dlat, dlon = _jitter(rng, 0.0015)
                        day_events.append(
                            _make_event(
                                rng,
                                user,
                                when,
                                user.work[0] + dlat,
                                user.work[1] + dlon,
                                "commute",
                                rng.choice(streets),
                            )
                        )
                if rng.random() < 0.4:
                    when = to_utc(
                        day.replace(
                            hour=rng.choice([19, 20, 21, 22, 23]), minute=rng.randint(0, 59)
                        )
                    )
                    if when <= now:
                        dlat, dlon = _jitter(rng, 0.0015)
                        day_events.append(
                            _make_event(
                                rng,
                                user,
                                when,
                                user.home[0] + dlat,
                                user.home[1] + dlon,
                                "night",
                                rng.choice(streets),
                            )
                        )

            if user.persona == "traveller" and rng.random() < 0.35:
                other = rng.choice([c for c in CITIES if c.region == user.city.region])
                when = to_utc(day.replace(hour=rng.randint(9, 21), minute=rng.randint(0, 59)))
                if when <= now:
                    dlat, dlon = _jitter(rng, 0.03)
                    day_events.append(
                        _make_event(
                            rng,
                            user,
                            when,
                            other.lat + dlat,
                            other.lon + dlon,
                            "city",
                            rng.choice(other.street_names),
                        )
                    )

            if user.persona == "city" or (user.persona == "commuter" and rng.random() < 0.35):
                when = to_utc(day.replace(hour=rng.randint(10, 20), minute=rng.randint(0, 59)))
                if when <= now and rng.random() < 0.7 * user.activity:
                    dlat, dlon = _jitter(rng, 0.04)
                    day_events.append(
                        _make_event(
                            rng,
                            user,
                            when,
                            user.city.lat + dlat,
                            user.city.lon + dlon,
                            "city",
                            rng.choice(streets),
                        )
                    )

            # Carpool partner mirrors the other user's commute reports in space/time.
            if user.pair_with and day_events:
                partner = by_username.get(user.pair_with)
                if partner and user.username < partner.username:
                    for ev in day_events[:2]:
                        raw = json.loads(ev["raw_json"])
                        when = datetime.fromtimestamp(ev["timestamp_ms"] / 1000, tz=timezone.utc)
                        when = when + timedelta(seconds=rng.randint(30, 150))
                        if when > now:
                            continue
                        lat = ev["latitude"] + rng.uniform(-0.0015, 0.0015)
                        lon = ev["longitude"] + rng.uniform(-0.0015, 0.0015)
                        mirror = _make_event(
                            rng, partner, when, lat, lon, "commute", raw.get("street") or "Route"
                        )
                        day_events.append(mirror)

            region_events.extend(day_events)

    for region_events in events.values():
        region_events.sort(key=lambda e: e["timestamp_ms"])
    return events


def seed_demo_databases(
    data_dir: str | os.PathLike[str],
    *,
    seed: int = 1337,
    days: int = 14,
    now: datetime | None = None,
    reset: bool = False,
) -> Dict[str, Any]:
    """Write generated events to per-region SQLite databases and status files."""
    from database import Database

    data_dir = str(data_dir)
    os.makedirs(data_dir, exist_ok=True)
    events_by_region = generate_demo_events(seed=seed, days=days, now=now)
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)

    summary: Dict[str, Any] = {"regions": {}, "total_events": 0, "total_users": 0}
    all_users: set[str] = set()
    all_types: Dict[str, int] = {}

    for region, events in events_by_region.items():
        db_path = os.path.join(data_dir, f"waze_{region}.db")
        if reset and os.path.exists(db_path):
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.remove(db_path + suffix)
                except OSError:
                    pass
        db = Database(db_path)
        inserted = 0
        daily: Dict[str, Dict[str, Any]] = {}
        for event in events:
            if not db.insert_event(event):
                continue
            inserted += 1
            db.upsert_tracked_user(event["username"], event["timestamp_utc"])
            day = event["timestamp_utc"][:10]
            daily.setdefault(day, {"events": 0, "users": 0, "types": {}})
            daily[day]["events"] += 1
            daily[day]["types"][event["report_type"]] = (
                daily[day]["types"].get(event["report_type"], 0) + 1
            )
            all_types[event["report_type"]] = all_types.get(event["report_type"], 0) + 1
            all_users.add(event["username"])

        for day, day_stats in sorted(daily.items()):
            day_types: Dict[str, int] = day_stats["types"]
            db.update_daily_stats(
                date=day,
                events=day_stats["events"],
                users=day_stats["users"],
                requests=max(1, len(day_types) * 4),
                errors=0,
                cells=len({e["grid_cell"] for e in events if e["timestamp_utc"][:10] == day}),
                by_type=day_types,
            )
        db.close()

        summary["regions"][region] = {
            "events": inserted,
            "users": len({e["username"] for e in events}),
            "first_event": events[0]["timestamp_utc"] if events else None,
            "last_event": events[-1]["timestamp_utc"] if events else None,
            "database": db_path,
        }
        summary["total_events"] += inserted
        summary["total_users"] = len(all_users)

    summary["total_users"] = len(all_users)
    summary["by_type"] = dict(sorted(all_types.items(), key=lambda kv: -kv[1]))
    summary["days"] = days
    summary["seed"] = seed
    summary["generated_at"] = now.isoformat()

    # A status file keeps the collector panel "live" instead of "stale".
    status = {
        "timestamp": now.isoformat(),
        "region": "worldwide",
        "cell_name": "demo_seed",
        "country": "GLOBAL",
        "cell_idx": len(CITIES),
        "total_cells": len(CITIES),
        "alerts_found": summary["total_events"],
        "new_events": summary["total_events"],
        "event_types": list(summary["by_type"].keys()),
        "status": "scanning",
        "demo": True,
    }
    with open(os.path.join(data_dir, "collector_status.json"), "w") as f:
        json.dump(status, f, indent=2)

    return summary


def clear_demo_databases(data_dir: str | os.PathLike[str]) -> List[str]:
    """Remove demo databases (and their WAL sidecars). Returns removed paths."""
    removed: List[str] = []
    data_dir = str(data_dir)
    for region in sorted({c.region for c in CITIES}):
        base = os.path.join(data_dir, f"waze_{region}.db")
        for suffix in ("", "-wal", "-shm"):
            path = base + suffix
            if os.path.exists(path):
                os.remove(path)
                removed.append(path)
    status = os.path.join(data_dir, "collector_status.json")
    if os.path.exists(status):
        os.remove(status)
        removed.append(status)
    return removed


def is_demo_dataset(data_dir: str | os.PathLike[str]) -> bool:
    """True when the status file marks the data as synthetic demo data."""
    status = os.path.join(str(data_dir), "collector_status.json")
    try:
        with open(status) as f:
            return bool(json.load(f).get("demo"))
    except (OSError, ValueError):
        return False
