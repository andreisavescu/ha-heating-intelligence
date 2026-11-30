"""Small, safe diagnostics helpers for Recorder history failures."""

from __future__ import annotations

SUCCESS_CACHE_TTL_SECONDS = 6 * 60 * 60
FAILURE_RETRY_TTL_SECONDS = 5 * 60
# v0.27.2: force a fresh Recorder pass after adding attribute-level solar
# history auditing and correcting the targeted irradiance metadata read.
RECORDER_HISTORY_ANALYSIS_VERSION = 7



def audit_solar_history_metadata(states) -> dict:
    """Summarize whether Recorder solar rows retain explicit unit metadata."""
    rows = list(states or [])
    states_with_attributes = 0
    states_with_unit = 0
    unit_counts = {}
    for row in rows:
        attributes = getattr(row, "attributes", None)
        if attributes is None and isinstance(row, dict):
            attributes = row.get("attributes")
        attributes = attributes or {}
        if attributes:
            states_with_attributes += 1
        unit = attributes.get("unit_of_measurement")
        if unit is not None and str(unit).strip():
            states_with_unit += 1
            label = str(unit).strip()
            unit_counts[label] = unit_counts.get(label, 0) + 1
    if not rows:
        status = "no_history"
    elif states_with_unit:
        status = "attributes_available"
    elif states_with_attributes:
        status = "attributes_present_unit_missing"
    else:
        status = "attributes_missing"
    return {
        "history_metadata_status": status,
        "history_state_count": len(rows),
        "history_states_with_attributes": states_with_attributes,
        "history_states_with_unit": states_with_unit,
        "recorder_query_unit_counts": unit_counts,
    }

def recorder_history_cache_ttl(summary: dict | None) -> int:
    """Retry failed Recorder/history passes quickly; cache successful analysis longer."""
    if (summary or {}).get("analysis_schema_version") != RECORDER_HISTORY_ANALYSIS_VERSION:
        return 0
    status = (summary or {}).get("status")
    if status in {"recorder_query_failed", "history_processing_failed"}:
        return FAILURE_RETRY_TTL_SECONDS
    return SUCCESS_CACHE_TTL_SECONDS


def build_recorder_failure_summary(
    *,
    failed_stage: str,
    error: Exception,
    entity_count: int,
    history_days: int,
    attempted_at: str,
) -> dict:
    """Return actionable failure metadata without retaining Recorder payloads."""
    status = (
        "recorder_query_failed"
        if failed_stage == "recorder_query"
        else "history_processing_failed"
    )
    return {
        "status": status,
        "source": "home_assistant_recorder",
        "failed_stage": failed_stage,
        "exception_type": type(error).__name__,
        "exception_message": str(error)[:500],
        "attempted_at": attempted_at,
        "requested_history_days": history_days,
        "entity_count": entity_count,
        "entities_with_history": 0,
        "total_samples": 0,
        "entities": {},
        "raw_history_retained": False,
        "retry_after_seconds": FAILURE_RETRY_TTL_SECONDS,
        "note": (
            "Recorder query failed; live operation is unaffected."
            if failed_stage == "recorder_query"
            else "Recorder returned history, but thermal history processing failed; live operation is unaffected."
        ),
    }
