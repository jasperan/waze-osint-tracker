"""Predictive presence module — predict where a user will be at a given day/hour."""

from datetime import datetime, timezone
from typing import Dict, List, Optional, Set, Tuple

import numpy as np
from sklearn.cluster import DBSCAN

from utils import haversine_m as _haversine_m

_EARTH_RADIUS_M = 6_371_000


def _to_radians_matrix(coords: np.ndarray) -> np.ndarray:
    """Convert an (N, 2) array of [lat, lon] degrees to radians."""
    return np.deg2rad(coords)


def _haversine_distance_matrix(coords_rad: np.ndarray) -> np.ndarray:
    """Pairwise haversine distance matrix from an (N, 2) radians array."""
    lat = coords_rad[:, 0]
    lon = coords_rad[:, 1]
    dlat = lat[:, None] - lat[None, :]
    dlon = lon[:, None] - lon[None, :]
    a = np.sin(dlat / 2) ** 2 + np.cos(lat[:, None]) * np.cos(lat[None, :]) * np.sin(dlon / 2) ** 2
    return 2 * _EARTH_RADIUS_M * np.arcsin(np.sqrt(a))


def prepare_presence(events: List[Dict]) -> Dict:
    """Pre-bucket a user's events by (day-of-week, hour) and cache histograms.

    Presence predictions repeatedly ask the same user's event list for many
    (dow, hour) slots.  Parsing every timestamp on every call dominates the
    runtime of encounter prediction, so bucket once and reuse.
    """
    buckets: Dict[Tuple[int, int], List[Dict]] = {}
    hour_counts: Dict[int, int] = {}
    dow_counts: Dict[int, int] = {}
    for ev in events:
        ts_ms = ev.get("timestamp_ms")
        if ts_ms is None:
            continue
        ts = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
        dow = ts.weekday()
        hour = ts.hour
        buckets.setdefault((dow, hour), []).append(ev)
        hour_counts[hour] = hour_counts.get(hour, 0) + 1
        dow_counts[dow] = dow_counts.get(dow, 0) + 1
    return {
        "events": events,
        "buckets": buckets,
        "hour_counts": hour_counts,
        "dow_counts": dow_counts,
        "total": sum(hour_counts.values()),
    }


def candidate_slots(prepared: Dict, hour_tolerance: int = 1) -> Set[Tuple[int, int]]:
    """Slots that could have at least two matching events for this user."""
    slots: Set[Tuple[int, int]] = set()
    buckets = prepared["buckets"]
    for dow, hour in buckets:
        for delta in range(-hour_tolerance, hour_tolerance + 1):
            slots.add((dow, (hour + delta) % 24))
    return {slot for slot in slots if len(_matching_events(prepared, *slot, hour_tolerance)) >= 2}


def _matching_events(
    prepared: Dict, target_dow: int, target_hour: int, hour_tolerance: int
) -> List[Dict]:
    buckets = prepared["buckets"]
    matching: List[Dict] = []
    for delta in range(-hour_tolerance, hour_tolerance + 1):
        matching.extend(buckets.get((target_dow, (target_hour + delta) % 24), ()))
    return matching


def predict_presence_prepared(
    prepared: Dict,
    target_dow: int,
    target_hour: int,
    hour_tolerance: int = 1,
) -> Optional[Dict]:
    """Predict a user's location from pre-bucketed events (see prepare_presence)."""
    events = prepared["events"]
    if len(events) < 3:
        return None

    matching = _matching_events(prepared, target_dow, target_hour, hour_tolerance)
    if len(matching) < 2:
        return None

    # --- DBSCAN clustering (eps in meters, haversine metric) ---
    coords = np.array([[e["latitude"], e["longitude"]] for e in matching])
    coords_rad = _to_radians_matrix(coords)
    dist_matrix = _haversine_distance_matrix(coords_rad)

    db = DBSCAN(eps=500, min_samples=2, metric="precomputed")
    labels = db.fit_predict(dist_matrix)

    # find the largest non-noise cluster
    unique_labels = set(labels)
    unique_labels.discard(-1)
    if not unique_labels:
        return None

    best_label = max(unique_labels, key=lambda lbl: np.sum(labels == lbl))
    cluster_mask = labels == best_label
    cluster_coords = coords[cluster_mask]
    cluster_size = int(cluster_mask.sum())

    # --- centroid ---
    centroid_lat = float(np.mean(cluster_coords[:, 0]))
    centroid_lon = float(np.mean(cluster_coords[:, 1]))

    # --- radius: 2 * std-dev of distances from centroid ---
    dists = np.array(
        [_haversine_m(centroid_lat, centroid_lon, lat, lon) for lat, lon in cluster_coords]
    )
    radius_m = 2 * float(np.std(dists)) if len(dists) > 1 else 500.0
    radius_km = radius_m / 1000

    # --- confidence ---
    cluster_ratio = cluster_size / len(matching)

    total_hour_events = prepared["total"]
    hour_weight = (
        prepared["hour_counts"].get(target_hour, 0) / total_hour_events if total_hour_events else 0
    )
    dow_weight = (
        prepared["dow_counts"].get(target_dow, 0) / total_hour_events if total_hour_events else 0
    )

    raw_confidence = cluster_ratio * (1 + hour_weight) * (1 + dow_weight)
    confidence = min(raw_confidence, 1.0)

    return {
        "latitude": centroid_lat,
        "longitude": centroid_lon,
        "confidence": round(confidence, 4),
        "radius_km": round(radius_km, 4),
        "evidence_count": cluster_size,
    }


def predict_presence(
    events: List[Dict],
    target_dow: int,
    target_hour: int,
    hour_tolerance: int = 1,
) -> Optional[Dict]:
    """Predict a user's location for a given day-of-week and hour.

    Parameters
    ----------
    events : list[dict]
        Each dict must have keys: latitude, longitude, timestamp_ms, report_type.
    target_dow : int
        ISO day-of-week (0 = Monday, 6 = Sunday).
    target_hour : int
        Hour of day (0-23).
    hour_tolerance : int
        Allowed deviation in hours when matching events.

    Returns
    -------
    dict or None
        {latitude, longitude, confidence, radius_km, evidence_count} or None.
    """
    return predict_presence_prepared(
        prepare_presence(events), target_dow, target_hour, hour_tolerance
    )


def build_slot_predictions(
    events: List[Dict],
    hour_tolerance: int = 1,
) -> Dict[Tuple[int, int], Dict]:
    """Predict presence for every active (dow, hour) slot of one user."""
    prepared = prepare_presence(events)
    if len(events) < 3:
        return {}
    predictions: Dict[Tuple[int, int], Dict] = {}
    for slot in candidate_slots(prepared, hour_tolerance):
        pred = predict_presence_prepared(prepared, slot[0], slot[1], hour_tolerance)
        if pred is not None:
            predictions[slot] = pred
    return predictions
