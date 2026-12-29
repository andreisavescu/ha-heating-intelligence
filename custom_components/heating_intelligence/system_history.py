"""Compact persistent time-series snapshots for the system dashboard."""
from __future__ import annotations
from datetime import datetime, timedelta
import math
SAMPLE_INTERVAL_SECONDS = 300
RETENTION_DAYS = 30
MAX_SAMPLES = RETENTION_DAYS * 24 * 60 // (SAMPLE_INTERVAL_SECONDS // 60)
def _finite(value):
    try:
        number = float(value)
        return round(number, 2) if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None
def record_system_sample(history: dict, now: datetime, snapshot: dict) -> list[dict]:
    """Store one compact system snapshot every five minutes and retain 30 days."""
    samples = history.setdefault("system_samples", [])
    if samples:
        try:
            previous = datetime.fromisoformat(samples[-1]["time"])
            if (now - previous).total_seconds() < SAMPLE_INTERVAL_SECONDS:
                return samples
        except (KeyError, TypeError, ValueError):
            pass
    sample = {
        "time": now.isoformat(),
        "thermal_power_w": _finite(snapshot.get("thermal_power_w")),
        "pump_power_w": _finite(snapshot.get("pump_power_w")),
        "boiler_power_w": _finite(snapshot.get("boiler_power_w")),
        "active_flow_l_min": _finite(snapshot.get("active_flow_l_min")),
        "water_supply_c": _finite(snapshot.get("water_supply_c")),
        "water_return_c": _finite(snapshot.get("water_return_c")),
        "indoor_average_c": _finite(snapshot.get("indoor_average_c")),
        "outdoor_c": _finite(snapshot.get("outdoor_c")),
        "attic_c": _finite(snapshot.get("attic_c")),
        "burner": snapshot.get("burner"),
        "burner_on": (1.0 if str(snapshot.get("burner")).lower() in ("on", "true", "1", "heating") else 0.0) if str(snapshot.get("burner")).lower() in ("on", "true", "1", "heating", "off", "false", "0") else None,
        "modulation": _finite(snapshot.get("modulation")),
        "modulation_output_kw": _finite(snapshot.get("modulation_output_kw")),
        "modulation_calibrated_output_kw": _finite(snapshot.get("modulation_calibrated_output_kw")),
        "circuits": {str(k): {"name": str(v.get("name", k)), "active": bool(v.get("flow_active")), "flow_l_min": _finite(v.get("active_configured_flow_l_min")), "thermal_power_w": _finite(v.get("estimated_thermal_power_w")), "pump_id": v.get("pump_id"), "demand_floor": v.get("demand_floor", "unassigned"), "served_rooms": list(v.get("served_rooms") or v.get("demand_rooms") or [])} for k, v in (snapshot.get("circuits") or {}).items()},
        "rooms": {str(k): {"name": str(v.get("name", k)), "floor": v.get("floor", "unassigned"), "temperature_c": _finite(v.get("temperature")), "thermal_power_w": _finite(v.get("estimated_thermal_power_w")), "demand": bool(v.get("demand"))} for k, v in (snapshot.get("rooms") or {}).items()},
    }
    samples.append(sample)
    cutoff = now - timedelta(days=RETENTION_DAYS)
    # Samples are appended chronologically. Inspect only the oldest entries
    # until the retention boundary is reached; avoid reparsing the whole list
    # on every new five-minute sample.
    first_retained = 0
    while first_retained < len(samples):
        try:
            sample_time = datetime.fromisoformat(samples[first_retained]["time"])
        except (KeyError, TypeError, ValueError):
            first_retained += 1
            continue
        if sample_time >= cutoff:
            break
        first_retained += 1
    if first_retained:
        del samples[:first_retained]
    if len(samples) > MAX_SAMPLES:
        del samples[:-MAX_SAMPLES]
    history["system_samples"] = samples
    return samples
