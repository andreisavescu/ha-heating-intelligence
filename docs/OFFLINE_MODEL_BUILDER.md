# Offline Heating Intelligence Model Builder

The Home Assistant integration is intended to collect live measurements and account for energy. Historical identification and parameter fitting should run offline.

## Workflow

1. Install the integration release containing the **Export model data** action.
2. In the Heating Intelligence card, click **Export model data**. Home Assistant downloads a ZIP containing the configured model inputs and Recorder history for configured entities.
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

## Scope of the first builder version

The builder creates a versioned artifact from native Recorder temperature events. It performs multi-zone response identification, anchors absolute room parameters to the configured envelope, and calculates room thermal-capacity estimates.

It does **not** claim to identify solar and internal gains separately, nor does it physically calibrate UFH room heat delivery without independent heat-output measurements. A generated artifact is an analysis result, not an automatically accepted runtime model. Review its per-room status and quality before using it.

## Privacy

The export contains detailed temperature, occupancy-adjacent, window, humidity and other configured home-automation history. Treat it as private data. The builder runs locally and does not transmit the archive.
