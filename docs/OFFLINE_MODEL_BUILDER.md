# Offline Heating Intelligence Model Builder

## Architecture boundary

Heating Intelligence has a strict separation between live Home Assistant operation and physical modelling.

### Home Assistant: measurements and simple accounting

The integration is responsible for:

- Collecting live sensor readings.
- Estimating solar gains approximately from irradiance, glazing, shading and window orientation.
- Estimating internal gains from observed activity patterns, with explicit assumptions and confidence.
- Estimating ventilation losses from live humidity and window-event observations.
- Calculating room-level and whole-house heat-loss indicators from measured/accounted energy.
- Accounting for boiler energy and estimated UFH energy allocation.
- Maintaining daily, weekly, monthly and seasonal totals.

These are measurement, estimation and accounting tasks. They must not require a continuously running physical building simulation.

The HA runtime must not build or advance a coupled thermal network, maintain wall/slab thermal state nodes, identify physical parameters from Recorder history, or replay historical datasets. Avoid publishing large physical-model graphs or diagnostic payloads as entity attributes.

### Offline Model Builder: physical modelling

All work that requires a physical model or historical identification belongs in the explicitly user-invoked offline tool:

- Room and building thermal capacities and conductances.
- Wall, floor, screed, finish and furniture thermal mass.
- Coupling between rooms through shared walls and openings.
- Coupling to attic, ground and outdoor boundaries.
- Parameter identification and calibration from exported history.
- Historical replay, validation and comparison of alternative model structures.
- Experiments with physical assumptions and model complexity.

The builder runs locally on the user's computer. It must not execute as a background task in Home Assistant. Its output is an analysis artifact; it is not automatically imported into HA or treated as calibrated truth.

## Workflow

1. Install the integration release containing the **Export model data** action.
2. In the Heating Intelligence card, click **Export model data**. Home Assistant downloads a ZIP containing configured model inputs and Recorder history for configured entities.
3. Copy the ZIP to a computer with Python 3.10 or newer and a checkout of this repository.
4. From the repository root, run:

```bash
python tools/heating_intelligence_model_builder.py path/to/heating-intelligence-model-export.zip --output calibrated_model.json
```

5. Inspect `calibrated_model.json`, especially:
   - `identification.multizone_response`
   - `identification.absolute_room_parameters`
   - `identification.room_thermal_capacity`
   - `identification.envelope_conductance`
   - `limitations`

## Current builder scope and limitations

The current builder creates a versioned artifact from native Recorder temperature events. It performs multi-zone response identification, anchors absolute room parameters to the configured envelope, and calculates room thermal-capacity estimates.

The full physical inventory and coupled wall/floor network are not yet implemented in the offline artifact. They are future Offline Model Builder work, not justification for adding those calculations to the HA runtime.

The current builder does **not** claim to identify solar and internal gains separately, nor does it physically calibrate UFH room heat delivery without independent heat-output measurements. A generated artifact is an analysis result, not an automatically accepted runtime model. Review its per-room status and quality before using it.

## Performance and execution rules

- Export history only when the user explicitly requests it.
- Run dataset construction, parameter identification, coupled-network construction, simulation and replay only in the offline tool.
- Do not schedule recurring identification or simulation inside HA.
- Keep HA entity state and attributes focused on current measurements, accounting results and concise status.
- Offline algorithms may be computationally heavier, but should report input coverage, assumptions, fit quality and limitations.

## Privacy

The export contains detailed temperature, occupancy-adjacent, window, humidity and other configured home-automation history. Treat it as private data. The builder runs locally and does not transmit the archive.
