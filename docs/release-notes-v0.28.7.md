# 0.28.7 — Exploratory multi-zone modelling, ventilation learning and envelope thermal mass

## Room and UFH slab simulation

- Add an explicitly exploratory room-capacity lower bound so room-level experiments can run before effective room capacity is identified.
- Add separate room-level UFH slab nodes using the configured screed and floor-finish material priors.
- Initialise slab temperature from a configured slab sensor when available; otherwise expose the room-air initialisation assumption.
- Preserve missing lower-boundary paths as missing rather than fabricating a slab-to-ground connection.
- Improve Stage 6 Recorder candidate accounting and preserve cached historical analysis across restarts.

## Ventilation, occupancy and learning

- Add exploratory ventilation and ACH analysis using native Recorder CO₂, humidity, temperature, window and outdoor-humidity observations.
- Evaluate CO₂ decay only during confirmed window-open intervals; use humidity as corroborating evidence rather than an independently promoted measurement.
- Add contextual learning questions for window events, CO₂ rises and humidity rises, with persistent per-entry answers and event context.
- Add exploratory occupied-versus-empty residual comparisons without inferring watts per person or feeding the results into the RC solver.
- Add retrospective window-event reconstruction using native timestamps, including delayed temperature/humidity updates and their actual sensor-update lag.
- Estimate sensible ventilation heat-loss power and event energy only when the required observations are available. Retain events with insufficient CO₂ evidence while withholding unsupported ACH and heat-loss values.

## Envelope and internal-wall thermal mass

- Add editable construction material layers to opaque envelope surfaces, including Cemacon Evoceramic 24 LM and EPS 80 presets, with editable thickness, density, specific heat and conductivity.
- Keep the configured surface U-value as the whole-assembly value; material layers provide a separate static thermal-mass estimate.
- Calculate opaque envelope mass and heat capacity separately from existing UFH screed and floor-finish priors.
- Add an Internal Walls configuration flow to add, edit and remove shared partitions between configured rooms.
- Capture wall dimensions, thickness, openings, masonry properties and independent plaster thicknesses on both faces.
- Subtract openings from net wall area and allocate half of each shared wall's static mass to each adjacent room to avoid double counting at house level.
- Expose an inter-room conductance prior only when conductivity is explicitly configured; it remains unvalidated.

## Forecast and model-confidence safeguards

- Prevent the coupled physical forecast from treating an air-only capacity lower bound as an effective room capacity.
- Preserve live room temperatures when a physical forecast is withheld rather than replacing them with misleading simulated values.
- Keep low-confidence historical capacity estimates exploratory-only; do not promote them to validated physical parameters.
- Preserve the distinction between exploratory forecasts, static material priors, identified parameters and independently validated physical models.

## Interpretation and limitations

- Exploratory room/slab forecasts are experiments, not calibrated predictions.
- Room-air capacity is a lower bound and excludes furnishings and other participating building mass.
- Screed, floor finish, envelope layers and internal-wall capacities are static material/geometry priors; their dynamic coupling to room air or slab nodes is not established by this release.
- Ventilation/ACH and window-event heat-loss outputs are observational estimates. They are not automatically promoted into the RC solver.
- Occupancy-associated residuals are comparisons, not measured occupant heat gains.
- Configured circuit flows and allocated water-side heat do not constitute independent per-room heat metering.
- Existing chronological holdout, independent heat-delivery and physical-model validation gates remain in force. This release does not claim that all rooms are calibrated or physically validated.

## Configuration and upgrade notes

- Existing floor-finish and UFH screed configuration is preserved.
- Use the new **Envelope layers** options to add material layers to existing opaque envelope surfaces. The existing surface U-value continues to represent the complete assembly.
- Use **Internal walls** to enter measured partition geometry and material properties as they become available. Incomplete or unconfigured wall records should not be treated as measured physical parameters.
- No default internal partitions are invented; add the walls that apply to the actual room layout.
- Update through HACS and restart Home Assistant (or reload the integration).

## Included changes

- PR #166 — Enable exploratory room and UFH slab simulation.
- PR #168 — Add exploratory room, ventilation and occupancy learning.
- PR #169 — Add retrospective window ventilation and room heat-loss estimates.
- PR #170 — Withhold misleading room forecasts based on air-only capacity; add editable envelope layers and internal-wall thermal mass.
