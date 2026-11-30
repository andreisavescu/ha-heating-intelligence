"""Contextual event questions for user-labelled room-gain learning.

Questions are observational prompts, not inferred heat measurements. User answers
are retained separately and never promoted directly into physical parameters.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

def _num(value: Any) -> float | None:
    try:
        result = float(value)
        return result if result == result and abs(result) != float("inf") else None
    except (TypeError, ValueError):
        return None

def _time(value: Any) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp
    except (TypeError, ValueError):
        return None

def build_learning_questions(samples: list[dict], rooms: list[dict], answers: dict | None = None,
                             now: datetime | None = None, window_hours: int = 48) -> dict:
    """Detect discrete CO2/RH/temperature events and attach stable question IDs."""
    answers = answers or {}
    now = now or datetime.now(timezone.utc)
    room_names = {str(r.get("id")): str(r.get("name") or r.get("id")) for r in rooms}
    ordered = sorted((( _time(s.get("timestamp")), s) for s in samples), key=lambda x: x[0] or datetime.min.replace(tzinfo=timezone.utc))
    candidates = []
    # Window transitions are first-class events and must not inherit the
    # 5–90 minute spacing requirement used for slower CO2/RH activity prompts.
    for rid, name in room_names.items():
        room_rows = []
        for stamp, sample in ordered:
            if stamp is None or stamp < now - timedelta(hours=window_hours) or stamp > now + timedelta(minutes=5):
                continue
            row = (sample.get("rooms") or {}).get(rid) or {}
            room_rows.append((stamp, row))
        previous_window = None
        opened_at = None
        for stamp, row in room_rows:
            state = str(row.get("window") or "").strip().lower()
            is_open = state in {"on", "open", "true", "1"}
            is_closed = state in {"off", "closed", "false", "0"}
            if not (is_open or is_closed):
                continue
            if previous_window is False and is_open:
                opened_at = _time(row.get("window_timestamp")) or stamp
            elif previous_window is True and is_closed and opened_at is not None:
                closed_at = _time(row.get("window_timestamp")) or stamp
                identity = f"{rid}|{opened_at.isoformat()}|window_opened"
                event_id = hashlib.sha256(identity.encode()).hexdigest()[:20]
                candidates.append({
                    "event_id": event_id, "room_id": rid, "room_name": name,
                    "timestamp": opened_at.isoformat(),
                    "duration_minutes": round((closed_at - opened_at).total_seconds() / 60, 1),
                    "signals": [{"kind": "window_opened", "delta": 1, "unit": "event"}],
                    "question": "Was a window opened around this time?",
                    "answer_options": ["window_opened", "door_opened", "sensor_false_positive", "unsure"],
                    "interpretation": "user_context_label_only_not_a_measured_heat_gain",
                })
                opened_at = None
            previous_window = is_open

    for rid, name in room_names.items():
        rows = []
        for stamp, sample in ordered:
            if stamp is None or stamp < now - timedelta(hours=window_hours) or stamp > now + timedelta(minutes=5):
                continue
            row = (sample.get("rooms") or {}).get(rid) or {}
            rows.append((stamp, row))
        previous = None
        for stamp, row in rows:
            if previous:
                p_stamp, p = previous
                minutes = (stamp - p_stamp).total_seconds() / 60
                if 5 <= minutes <= 90:
                    co2_0, co2_1 = _num(p.get("co2")), _num(row.get("co2"))
                    rh_0, rh_1 = _num(p.get("humidity")), _num(row.get("humidity"))
                    t_0, t_1 = _num(p.get("temperature")), _num(row.get("temperature"))
                    signals = []
                    if co2_0 is not None and co2_1 is not None and co2_1 - co2_0 >= 200:
                        signals.append({"kind":"co2_rise","delta":round(co2_1-co2_0),"unit":"ppm"})
                    if rh_0 is not None and rh_1 is not None and rh_1-rh_0 >= 8:
                        signals.append({"kind":"humidity_rise","delta":round(rh_1-rh_0,1),"unit":"%RH"})
                    if t_0 is not None and t_1 is not None and t_1-t_0 >= 0.15:
                        signals.append({"kind":"temperature_rise","delta":round(t_1-t_0,2),"unit":"°C"})
                    window_before = str(p.get("window") or "").strip().lower()
                    window_after = str(row.get("window") or "").strip().lower()
                    window_opened = window_before in {"off", "closed", "false", "0"} and window_after in {"on", "open", "true", "1"}
                    if window_opened:
                        signals.append({"kind":"window_opened","delta":1,"unit":"event"})
                    kinds = {s["kind"] for s in signals}
                    # Temperature rise is supporting evidence, not a standalone
                    # reason to ask the user to label an event.
                    meaningful = bool(kinds & {"co2_rise", "humidity_rise", "window_opened"})
                    if meaningful:
                        primary = ("window" if "window_opened" in kinds else
                                   "occupancy" if "co2_rise" in kinds else "moisture_source")
                        identity = f"{rid}|{stamp.isoformat()}|{','.join(sorted(kinds))}"
                        event_id = hashlib.sha256(identity.encode()).hexdigest()[:20]
                        candidates.append({
                            "event_id":event_id,"room_id":rid,"room_name":name,
                            "timestamp":stamp.isoformat(),"duration_minutes":round(minutes,1),
                            "signals":signals,
                            "question":("Was a window opened around this time?" if primary == "window" else
                                        "Was someone in this room around this time?" if primary == "occupancy" else
                                        "Was there a moisture-producing activity in this room?"),
                            "answer_options":(["window_opened","door_opened","sensor_false_positive","unsure"] if primary == "window" else
                                              ["occupied","unoccupied","unsure"] if primary == "occupancy" else
                                              ["shower","cooking","laundry_or_cleaning","other_moisture_source","none","unsure"]),
                            "interpretation":"user_context_label_only_not_a_measured_heat_gain",
                        })
            previous = (stamp, row)
    # Collapse only detections of the same signal type in the same room
    # when they fall within a rolling 30-minute cluster. Later events remain
    # eligible, even when they have the same signal signature.
    candidates.sort(key=lambda x: x["timestamp"])
    deduped = []
    last_kept_by_key: dict[tuple[str, tuple[str, ...]], datetime] = {}
    for item in candidates:
        key = (item["room_id"], tuple(sorted(s["kind"] for s in item["signals"])))
        stamp = _time(item["timestamp"])
        if stamp is None:
            continue
        previous_stamp = last_kept_by_key.get(key)
        if previous_stamp is not None and (stamp - previous_stamp).total_seconds() <= 30 * 60:
            continue
        last_kept_by_key[key] = stamp
        item["answer"] = answers.get(item["event_id"])
        deduped.append(item)
    deduped.sort(key=lambda x: x["timestamp"], reverse=True)
    deduped = deduped[:20]
    pending = [q for q in deduped if not q.get("answer")]
    return {
        "status":"questions_waiting" if pending else "no_pending_questions",
        "pending_count":len(pending),
        "pending":pending,
        "recent_questions":deduped,
        "labelled_observations":[
            {**(item.get("event") or {}), "answer":item.get("answer"),
             "notes":item.get("notes",""), "answered_at":item.get("answered_at"),
             "label_type":item.get("label_type","user_confirmed_context_not_heat_measurement")}
            for item in answers.values() if isinstance(item, dict)
        ],
        "answered_observation_count":len(answers),
        "answer_storage":"persistent_per_config_entry",
        "interpretation":"Answers label event context only; they are not watts and do not directly update RC parameters.",
    }
