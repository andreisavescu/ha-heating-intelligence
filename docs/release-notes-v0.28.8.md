# Heating Intelligence 0.28.8

## Performance and stability

- Cache retrospective window-ventilation analysis between Recorder history refreshes instead of rebuilding it on every 10-second coordinator update.
- Index CO₂, temperature, humidity and outdoor-temperature observations once per room.
- Use timestamp-based binary searches for each window event rather than rescanning the complete Recorder history for every event.
- Add a large-history regression test to ensure timestamp parsing scales with the number of samples, not the number of samples multiplied by the number of window events.

## Behaviour

The ventilation analysis remains exploratory. Existing event detection, sensor timestamp alignment, ACH fitting, heat-loss estimates and the policy that prevents ventilation estimates from entering the physical RC solver are retained.

## Upgrade

Update through HACS and restart Home Assistant.
