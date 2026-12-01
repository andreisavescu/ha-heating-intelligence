# Heating Intelligence 0.28.12

## Stability and event-loop responsiveness

- Move the expensive native Recorder-history transformation and thermal identification pipeline into Home Assistant's executor. Required entity states and ConfigEntry options are copied on the event loop before the worker starts; the worker operates on captured data.
- Move the state-independent physical-model experiment pipeline and historical multi-zone observation-model build into the executor, with a coordinator lock to prevent overlapping physical-model runs for one entry.
- Cache the explicit envelope/material inventory and Stage 3 static thermal-capacity calculation for the lifetime of a config entry. Configuration changes already reload the entry and therefore rebuild the cache.
- Cache coupled native-Recorder validation by its historical samples, room/parameter inputs, topology, Stage 5 transfer status and eligibility settings instead of recomputing it on every 10-second live update.
- Serialize each diagnostic JSON source once per coordinator snapshot and reuse the chunks for all corresponding payload entities and metadata sensors.
- Throttle full history-store writes to at most once per minute during ordinary sampling, while preserving immediate saves for pump/timer transitions and immediate persistence after successful Recorder refreshes.
- Cancel coordinator-owned Recorder tasks after unload and clean them up if platform setup fails.

## Compatibility and retained configuration

- No envelope surfaces, Cemacon/EPS material layers, internal walls, floor finishes, UFH screed thicknesses, room settings, entity IDs, or stored Recorder history are removed or reset.
- The live coordinator interval remains 10 seconds; pump and room sampling cadence is not changed.
- Historical results remain in the existing payload and entity contracts.

## Validation

- Add AST regression guards for executor dispatch, cache placement, payload reuse, throttled persistence and task cleanup.
- The changes do not claim a measured CPU-runtime improvement; verify runtime responsiveness and CPU use on a separate HA test instance after CI passes.
