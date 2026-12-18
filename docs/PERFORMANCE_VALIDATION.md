# Runtime performance and Recorder validation

Use this checklist when validating a release on a real Home Assistant instance. Compare against a baseline with the same room/circuit configuration and similar heating activity.

## 1. Coordinator timing

The coordinator emits a warning when a complete update takes at least 1 second:

- Log message: `Heating Intelligence coordinator update took ...`
- The message includes the five slowest named stages.
- Dashboard materialization has its own warning at 1 second.

Collect at least 100 updates after startup transients. Record median, p95, maximum, and the five slowest stages. Investigate sustained updates above 1 second or any stage that grows over time.

## 2. Memory

Use Home Assistant's System Monitor integration (or the host's existing memory monitor) to record process memory:

1. Record HA process memory after startup and after the integration has completed its first refresh.
2. Record it again after 1 hour and 24 hours under normal operation.
3. Compare against the same measurements before the release.
4. Check for a monotonic increase rather than relying on a single peak.

The integration intentionally does not sample process RSS on every coordinator refresh: that would add platform-specific work and report whole-HA memory rather than memory attributable to this integration.

## 3. Recorder attributes

Check Home Assistant logs for warnings that state attributes exceed Recorder's 16,384-byte limit. No Heating Intelligence entity should produce such a warning.

For an exported overview attribute object, run:

```bash
python tools/profile_recorder_payloads.py overview-attributes.json
```

The utility reports serialized size, 9 kB chunk count, compaction time, peak Python allocation, and whether the compact overview stays below the Recorder limit. It exits non-zero if the compacted object exceeds 16,384 bytes.

## 4. Regression suite

Run the repository CI suite. It includes:

- named coordinator-stage timing instrumentation;
- checks that historical Recorder identification stays outside the live coordinator;
- payload chunking and overview attribute-size tests;
- scalar-only boiler experiment attribute tests;
- checks that retired offline-identification entities are not registered.

## Acceptance criteria

- No Recorder attribute-size warnings from Heating Intelligence.
- No sustained coordinator update duration above 1 second.
- No continuing memory growth after normal startup and cache warm-up.
- No loss of live room monitoring, solar/internal-gain diagnostics, heat-loss accounting, boiler energy, or UFH hydraulic/energy monitoring.
- Historical identification is performed with the offline Model Builder, not in the live 10-second update loop.
