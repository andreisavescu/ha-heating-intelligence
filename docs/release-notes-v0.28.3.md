# 0.28.3 — Exploratory multi-zone room modelling and UFH allocation

## Thermal identification diagnostics

- Separate shared Recorder timeline candidates from room-specific candidate, aggregated, eligible and rejected interval totals.
- Add per-room eligibility and rejection percentages so shared timeline counts are not confused with summed room intervals.
- Add an unconstrained signed companion regression alongside the existing non-negative response fit. Report signed normalized rates, negative-rate predictors, weighted residual comparisons and diagnoses for coefficients pinned at the NNLS zero boundary.
- Keep signed diagnostic rates out of physical parameters, forecasts and validation.

## Exploratory room forecasts and thermal-mass sensitivity

- Allow room-level exploratory forecasts to run from an explicitly labelled air-only sensible-capacity lower bound when no anchored/effective capacity is available.
- Expose the capacity basis and keep exploratory forecasts separate from provisional or validated physical capacity.
- Add a geometric capacity sensitivity range spanning room-air capacity and a configured air-plus-floor-material scenario.
- Propagate the scenario range into forecast temperature sensitivity outputs. This is a broad what-if bound, not an identified effective capacity or statistical confidence interval; the UFH slab remains a separate delayed thermal state.

## Solar and residual-gain diagnostics

- Let residual diagnostics consume the nested room-capacity payload, including exploratory air-only capacity where applicable.
- Propagate geometric capacity sensitivity through room residual calculations and expose interval and median residual ranges.
- Keep solar irradiance as a measured covariate only. Residuals are exploratory and are not identified solar/internal gains.
- Do not populate solver gain inputs or feed exploratory residuals back into the physical solver.

## UFH water-side heat allocation

- Allocate measured system-side water heat output and integrated energy across room-level UFH nodes using configured circuit-flow weights.
- Split shared circuit weights across configured served rooms and expose room/floor allocations, allocation shares and provenance.
- Withhold allocation when measured system output or usable room-flow weights are unavailable.
- Preserve the distinction between measured system-side heat and estimated room-level allocation. Configured circuit flows are not per-circuit flow measurements.

## Physical-model limitations

- Exploratory forecasts and diagnostics do not mean room models are calibrated or physically validated.
- Allocated water-side heat remains an estimate at room level and is not fed into the RC solver.
- No slab temperature or slab-to-room conductance is inferred from this allocation.
- Material capacities remain priors; physical transfer coefficients and solver promotion remain subject to independent slab-state evidence, sufficient excitation and the existing validation gates.
- This release does not claim solar/internal gains have been identified or separated.

## Included changes

- PR #159 — Fix per-room thermal identification eligibility accounting.
- PR #160 — Diagnose zero-boundary multi-zone thermal response fits.
- PR #161 — Enable exploratory room forecasts from air-only capacity lower bounds.
- PR #162 — Expose exploratory room forecast sensitivity from geometric thermal mass.
- PR #163 — Enable exploratory solar and residual-gain diagnostics.
- PR #164 — Allocate measured UFH water-side heat across room circuits.
