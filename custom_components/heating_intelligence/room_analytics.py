"""Persistent room-level heating demand analytics.

Binary demand sensors use their actual boolean state: "on" means demand;
"off", "unknown", "unavailable", and a missing entity mean no demand.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any


HISTORY_DAYS = 50
MAX_CYCLE_RECORDS = 2000


def demand_is_active(state: str | None) -> bool:
    """Return whether the configured binary demand sensor is actively on."""
    return state == "on"


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _add_interval_to_daily(
    daily: dict[str, dict[str, Any]],
    start: datetime,
    end: datetime,
) -> None:
    """Split an aware interval at local midnights and add seconds per date."""
    if end.astimezone(timezone.utc) <= start.astimezone(timezone.utc):
        return
    cursor = start
    while cursor.date() < end.date():
        next_midnight = datetime.combine(
            cursor.date() + timedelta(days=1), time.min, tzinfo=cursor.tzinfo
        )
        seconds = max(0.0, (next_midnight.astimezone(timezone.utc) - cursor.astimezone(timezone.utc)).total_seconds())
        bucket = daily.setdefault(cursor.date().isoformat(), {})
        bucket["demand_seconds"] = float(bucket.get("demand_seconds", 0.0)) + seconds
        cursor = next_midnight
    seconds = max(0.0, (end.astimezone(timezone.utc) - cursor.astimezone(timezone.utc)).total_seconds())
    if seconds:
        bucket = daily.setdefault(cursor.date().isoformat(), {})
        bucket["demand_seconds"] = float(bucket.get("demand_seconds", 0.0)) + seconds


def update_room_history(
    history: dict[str, Any],
    room_id: str,
    active: bool,
    state_changed: datetime | None,
    interval_start: datetime,
    now: datetime,
    continuity_gap: bool = False,
) -> dict[str, Any]:
    """Update one room's persisted history from a coordinator observation.

    HA's last_changed timestamp lets us place a detected transition at the
    source's actual transition time rather than at the next polling tick.
    """
    room = history.setdefault("rooms", {}).setdefault(
        room_id,
        {
            "last_demand": None,
            "cycle_start": None,
            "total_cycles": 0,
            "daily": {},
            "cycles": [],
        },
    )
    room.setdefault("daily", {})
    room.setdefault("cycles", [])
    previous = room.get("last_demand")
    cycle_start = _parse_datetime(room.get("cycle_start"))
    transition = state_changed or now

    if active and previous is not True:
        # On first observation, start counting now; do not backfill time from
        # before the integration was configured or Home Assistant restarted.
        cycle_start = (
            transition
            if transition.astimezone(timezone.utc) >= interval_start.astimezone(timezone.utc)
            else interval_start
        )
        room["cycle_start"] = cycle_start.isoformat()
        room["total_cycles"] = int(room.get("total_cycles", 0)) + 1
        bucket = room["daily"].setdefault(cycle_start.date().isoformat(), {})
        bucket["cycles_started"] = int(bucket.get("cycles_started", 0)) + 1

    if active:
        if previous is True and continuity_gap:
            # Preserve the ongoing cycle count, but do not claim that demand
            # remained continuous while Home Assistant was not observing it.
            cycle_start = now
            room["cycle_start"] = now.isoformat()
        start = interval_start
        if previous is not True:
            start = max(interval_start, transition)
        _add_interval_to_daily(room["daily"], start, now)
    elif previous is True:
        # Include the final active interval up to the source transition time.
        end = (
            now
            if now.astimezone(timezone.utc) <= transition.astimezone(timezone.utc)
            else transition
        )
        _add_interval_to_daily(room["daily"], interval_start, end)
        if cycle_start is not None and end.astimezone(timezone.utc) >= cycle_start.astimezone(timezone.utc):
            duration = (end.astimezone(timezone.utc) - cycle_start.astimezone(timezone.utc)).total_seconds()
            room["cycles"].append(
                {
                    "start": cycle_start.isoformat(),
                    "end": end.isoformat(),
                    "start_date": cycle_start.date().isoformat(),
                    "duration_seconds": round(duration, 3),
                }
            )
            room["cycles"] = room["cycles"][-MAX_CYCLE_RECORDS:]
        room["cycle_start"] = None

    room["last_demand"] = active

    # Keep a rolling 50-day demand ledger. This covers the current calendar
    # month and week; long-term identification uses separately exported Recorder data.
    cutoff = now.date() - timedelta(days=HISTORY_DAYS)
    room["daily"] = {
        key: value
        for key, value in room["daily"].items()
        if date.fromisoformat(key) >= cutoff
    }
    return room


def room_statistics(room: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Calculate daily, Monday-based weekly and calendar-month statistics."""
    daily = room.get("daily", {})
    today = now.date()
    week_start = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)

    def sum_daily(start: date) -> tuple[float, int]:
        seconds = 0.0
        cycles = 0
        # Look up only the dates in the requested period instead of reparsing
        # the retained daily ledger three times on every coordinator refresh.
        for offset in range((today - start).days + 1):
            values = daily.get((start + timedelta(days=offset)).isoformat(), {})
            seconds += float(values.get("demand_seconds", 0.0))
            cycles += int(values.get("cycles_started", 0))
        return seconds, cycles

    today_seconds, today_cycles = sum_daily(today)
    week_seconds, week_cycles = sum_daily(week_start)
    month_seconds, month_cycles = sum_daily(month_start)

    def cycle_metrics(start: date) -> tuple[float | None, float | None, float | None]:
        durations = []
        start_key = start.isoformat()
        today_key = today.isoformat()
        # Completed cycles are appended chronologically; stop once the weekly
        # boundary is crossed instead of parsing up to 2,000 retained cycles.
        for item in reversed(room.get("cycles", [])):
            day_key = item.get("start_date")
            if not day_key:
                continue
            if day_key < start_key:
                break
            if day_key <= today_key:
                try:
                    durations.append(float(item["duration_seconds"]))
                except (KeyError, TypeError, ValueError):
                    continue
        if not durations:
            return None, None, None
        return (
            sum(durations) / len(durations),
            min(durations),
            max(durations),
        )

    average, shortest, longest = cycle_metrics(week_start)
    active_start = _parse_datetime(room.get("cycle_start"))
    active_duration = (
        max(0.0, (now.astimezone(timezone.utc) - active_start.astimezone(timezone.utc)).total_seconds())
        if room.get("last_demand") is True and active_start
        else 0.0
    )
    return {
        "demand_seconds_today": round(today_seconds),
        "demand_seconds_week": round(week_seconds),
        "demand_seconds_month": round(month_seconds),
        "cycles_today": today_cycles,
        "cycles_week": week_cycles,
        "cycles_month": month_cycles,
        "total_cycles": int(room.get("total_cycles", 0)),
        "average_cycle_seconds_week": round(average) if average is not None else None,
        "shortest_cycle_seconds_week": round(shortest) if shortest is not None else None,
        "longest_cycle_seconds_week": round(longest) if longest is not None else None,
        "active_cycle_seconds": round(active_duration),
    }
