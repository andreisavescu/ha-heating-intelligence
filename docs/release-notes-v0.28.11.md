# Heating Intelligence 0.28.11

## Performance and stability

- Keep Recorder-backed ventilation and learning analyses out of the 10-second live coordinator hot path.
- Cache Stage 6 native-Recorder residual analysis, legacy window/CO₂/humidity ventilation analysis, learning-question generation, and occupancy-associated residual analysis against their historical inputs.
- Refresh the live sensible ventilation heat-loss estimate from current room/outdoor temperatures without rescanning Recorder history.
- Invalidate learning diagnostics when a new Recorder snapshot arrives, room configuration or fallback weather inputs change, or a learning answer is saved.
- Refresh time-windowed learning questions on a five-minute boundary so questions age out without repeating full-history analysis every coordinator tick.
- Include fallback outdoor temperature in retrospective ventilation cache invalidation.

## Compatibility

- Preserve historical tags and releases from 0.28.7 through 0.28.10.
- No entity IDs, unique IDs, Recorder history, configuration options, or persisted learning answers are removed or reset.
- Ventilation and occupancy results remain exploratory and are not promoted into the physical RC solver.

## Validation

- Regression coverage verifies that Recorder-backed analyses are cached between live updates and invalidated by relevant changes.
- Full Python test suite, integration compilation, and Lovelace JavaScript syntax checks must pass before release.
