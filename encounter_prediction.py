"""Encounter prediction module — predict when and where two users might meet."""

from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from intel_prediction import (
    candidate_slots,
    predict_presence_prepared,
    prepare_presence,
)
from utils import haversine_km


def _build_encounter(
    dow: int,
    hour: int,
    pred_a: Dict,
    pred_b: Dict,
    dist: float,
    probability: float,
) -> Dict:
    """Combine two presence predictions into an encounter record."""
    total_conf = pred_a["confidence"] + pred_b["confidence"]
    weight_a = 0.5 if total_conf == 0 else pred_a["confidence"] / total_conf
    weight_b = 1.0 - weight_a

    meeting_lat = pred_a["latitude"] * weight_a + pred_b["latitude"] * weight_b
    meeting_lon = pred_a["longitude"] * weight_a + pred_b["longitude"] * weight_b
    radius = max(pred_a["radius_km"], pred_b["radius_km"])

    return {
        "dow": dow,
        "hour": hour,
        "latitude": round(meeting_lat, 6),
        "longitude": round(meeting_lon, 6),
        "probability": round(probability, 6),
        "radius_km": round(radius, 4),
        "distance_km": round(dist, 4),
        "evidence_a": pred_a["evidence_count"],
        "evidence_b": pred_b["evidence_count"],
    }


def _pair_probability(
    pred_a: Dict,
    pred_b: Dict,
    distance_threshold_km: float,
    min_confidence: float,
) -> Optional[Tuple[float, float]]:
    """Return (probability, distance_km) when the pair can meet, else None."""
    dist = haversine_km(
        pred_a["latitude"],
        pred_a["longitude"],
        pred_b["latitude"],
        pred_b["longitude"],
    )
    if dist >= distance_threshold_km:
        return None
    proximity_factor = max(0.0, 1.0 - dist / distance_threshold_km)
    probability = pred_a["confidence"] * pred_b["confidence"] * proximity_factor
    if probability < min_confidence:
        return None
    return probability, dist


def predict_encounters(
    events_a: List[Dict],
    events_b: List[Dict],
    distance_threshold_km: float = 2.0,
    min_confidence: float = 0.1,
) -> List[Dict]:
    """Predict likely encounters between two users across all day/hour slots.

    For each (dow, hour) slot where both users have enough evidence, predicts
    both locations; when they fall within distance_threshold_km, computes an
    encounter probability and a confidence-weighted meeting point.

    Returns a list of encounter dicts sorted by probability descending.
    """
    prepared_a = prepare_presence(events_a)
    prepared_b = prepare_presence(events_b)
    if len(events_a) < 3 or len(events_b) < 3:
        return []

    shared_slots = candidate_slots(prepared_a) & candidate_slots(prepared_b)
    encounters: List[Dict] = []

    for dow, hour in sorted(shared_slots):
        pred_a = predict_presence_prepared(prepared_a, dow, hour)
        if pred_a is None:
            continue
        pred_b = predict_presence_prepared(prepared_b, dow, hour)
        if pred_b is None:
            continue
        pair = _pair_probability(pred_a, pred_b, distance_threshold_km, min_confidence)
        if pair is None:
            continue
        probability, dist = pair
        encounters.append(_build_encounter(dow, hour, pred_a, pred_b, dist, probability))

    encounters.sort(key=lambda e: e["probability"], reverse=True)
    return encounters


def find_hotspot_encounters(
    user_events: Dict[str, List[Dict]],
    top_n: int = 20,
    distance_threshold_km: float = 2.0,
    min_events_per_user: int = 5,
    min_confidence: float = 0.1,
) -> List[Dict]:
    """Find the most likely encounters across all user pairs.

    Predicts each user's presence once per active (day, hour) slot, then only
    compares users that share a slot.  This turns the old O(users^2 * 168)
    pair-by-pair scan into a slot-indexed sweep that stays fast for hundreds
    of users.

    Returns the top_n overall, sorted by probability descending, with both
    canonical hotspot fields (lat, lon, users, day_of_week) and pair fields
    (user_a, user_b) populated.
    """
    eligible = {
        user: evts for user, evts in user_events.items() if len(evts) >= min_events_per_user
    }
    if len(eligible) < 2:
        return []

    # Precompute presence predictions per user, then index by slot.
    slot_index: Dict[Tuple[int, int], List[Tuple[str, Dict]]] = defaultdict(list)
    for user in sorted(eligible):
        prepared = prepare_presence(eligible[user])
        if len(eligible[user]) < 3:
            continue
        for slot in candidate_slots(prepared):
            pred = predict_presence_prepared(prepared, slot[0], slot[1])
            if pred is not None:
                slot_index[slot].append((user, pred))

    pair_encounters: Dict[Tuple[str, str], List[Dict]] = defaultdict(list)
    for (dow, hour), members in slot_index.items():
        if len(members) < 2:
            continue
        for i in range(len(members)):
            user_a, pred_a = members[i]
            for j in range(i + 1, len(members)):
                user_b, pred_b = members[j]
                pair = _pair_probability(pred_a, pred_b, distance_threshold_km, min_confidence)
                if pair is None:
                    continue
                probability, dist = pair
                record = _build_encounter(dow, hour, pred_a, pred_b, dist, probability)
                record["user_a"] = user_a
                record["user_b"] = user_b
                pair_encounters[(user_a, user_b)].append(record)

    all_encounters: List[Dict] = []
    for (user_a, user_b), records in pair_encounters.items():
        records.sort(key=lambda e: e["probability"], reverse=True)
        for enc in records[:3]:
            enc["lat"] = enc["latitude"]
            enc["lon"] = enc["longitude"]
            enc["day_of_week"] = enc["dow"]
            enc["users"] = [user_a, user_b]
            enc["evidence_count"] = enc["evidence_a"] + enc["evidence_b"]
            all_encounters.append(enc)

    all_encounters.sort(key=lambda e: e["probability"], reverse=True)
    return all_encounters[:top_n]
