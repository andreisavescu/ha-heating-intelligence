from custom_components.heating_intelligence.occupancy_gains import update_presence_gain


def test_presence_gain_integrates_only_previously_observed_occupied_interval():
    history = {"date": "2026-12-02", "last_state": None, "occupied_seconds_today": 0}
    first = update_presence_gain(history, True, 60, 70, "2026-12-02")
    assert first["power_w"] == 70
    assert first["energy_wh_today"] == 0
    second = update_presence_gain(history, True, 60, 70, "2026-12-02")
    assert second["occupied_seconds_today"] == 60
    assert second["energy_wh_today"] == 1.17


def test_presence_gain_does_not_count_unknown_period_or_assume_off():
    history = {"date": "2026-12-02", "last_state": True, "occupied_seconds_today": 120}
    result = update_presence_gain(history, None, 300, 70, "2026-12-02")
    assert result["power_w"] is None
    assert result["energy_wh_today"] is None
    assert result["occupied_seconds_today"] == 120
    assert history["last_state"] is None


def test_presence_gain_caps_long_poll_gap_and_resets_at_local_day_change():
    history = {"date": "2026-12-01", "last_state": True, "occupied_seconds_today": 900}
    result = update_presence_gain(history, True, 3600, 80, "2026-12-02")
    assert result["occupied_seconds_today"] == 0
    assert result["energy_wh_today"] == 0
    result = update_presence_gain(history, True, 900, 80, "2026-12-02")
    assert result["occupied_seconds_today"] == 300
    assert result["energy_wh_today"] == 6.67
