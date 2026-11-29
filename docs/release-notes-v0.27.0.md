# 0.27.0 — Event-driven physical-model identification and validation

## Physical-model evidence pipeline

- Reuse the same surface-derived outdoor envelope anchors in Stage 3 and the physical-model simulation audit. Expose anchor provenance and capacity-estimation source in diagnostics.
- Keep native Home Assistant Recorder events as the source of truth. The model dataset aligns channels at real event timestamps using bounded sample-and-hold and retains each source timestamp and age. It does not impose fixed cadence or synthesize room-temperature observations.
- Report per-room native temperature events, synchronized samples and core-eligible samples separately from the stricter complete-nine-room-state count. A zero complete-nine-room count is not disguised as a successful full-house observation.
- Use room-native temperature events for coupled chronological holdout evaluation. Score only fresh target observations, compare against persistence, and report per-room interval counts and confidence. The nine-room model is not marked validated unless every configured room beats persistence and independent water-side heat-delivery plus slab-transfer evidence is available.
- Integrate measured water-side heat output between adjacent fresh Recorder events, with a maximum gap limit rather than a fixed 30-minute cadence. Expose normalized flow, supply/return temperatures, delta-T, output power and integrated energy.
- Keep UFH screed and floor-finish storage priors separate from dynamic slab transfer. Measured system-side heat input is not relabelled as room-level delivery; room transfer remains withheld until independent slab-state evidence and defensible room-level heat allocation are available.
- Calculate Stage 6 net residual diagnostics room-by-room whenever a provisional anchored room capacity and outdoor-envelope conductance are available. Keep persistence validation and independent Stage 5 transfer as promotion gates; residuals remain diagnostic-only and never enter the live solver.
- Expose the estimated return temperature derived from calibrated modulation allocation and active configured circuit flow in Stage 5 and the measurement audit. Label it as derived/circular, not an independent water-side measurement.

## Solar irradiance

- Expose the configured sensor's live Home Assistant unit, current freshness and historical Recorder unit distribution in diagnostics.
- Normalize only explicitly supported W/m², kW/m² and mW/m² observations. Missing, stale or unsupported units are withheld rather than guessed.
- Keep global irradiance as a screening covariate. It is not treated as façade irradiance or converted into room solar watts without validated façade/window exposure and optical parameters.

## Scope protection

- No changes to pump behaviour, pump timers, burner modulation, modulation calibration, energy accounting, room heat allocation or the Lovelace card UI.
- Existing surface records, room geometry, window records, entity IDs and Recorder history remain in place.
- The configured open-staircase connection and fixed 12°C ground boundary assumption remain unchanged.

## Measurement limitations

The current setup has no live independent water-flow sensor, independently measured return-water temperature, or independent slab-temperature measurement. Manual configured circuit flowmeter values are available and are used only while circulation is confirmed active. The estimated return temperature derived from modulation and active configured flow is exposed for diagnostics, but cannot independently validate the same modulation-derived heat output. Room-level slab transfer coefficients and full coupled-model promotion remain withheld until independently identifying evidence exists. Stage 6 may still report provisional room residuals when its own capacity and boundary inputs are available; these residuals are not separated into solar/internal gains and are not fed into the solver.
