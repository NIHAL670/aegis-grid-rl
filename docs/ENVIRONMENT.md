# AegisGrid-v1 — environment specification (`aegis-grid-1.0.0`)

This document is normative: `core/env.py` and the independent `core/oracle.py`
both implement it, and they must agree bit-for-bit on every step.

## 1. Problem

The agent is a system operator for one week (T = 168 hourly steps) of a
32-bus, 4-area transmission grid. The objective is to minimize total cost,
where cost includes reliability penalties:

- gas fuel at use, and coal/oil fuel at purchase;
- start-up costs and O&M;
- commanded load shedding ($3,500/MWh);
- involuntary unserved energy from under-frequency load shedding or blackout
  ($9,000/MWh, the value of lost load);
- crews;
- an end-of-week emissions-cap penalty.

## 2. Structure (public, seeded per episode, identical across families)

- **Buses and lines.** 32 buses (8 per area). 48 lines: 32 area rings, 8
  intra-area chords and 8 inter-area ties. Each line has an integer
  susceptance `b`, a thermal rating `cap`, and a repair time (ring 8 h,
  chord 10 h, tie 14 h).
- **Units.** 16 units: 3 coal, 5 gas, 3 peaker, 2 hydro, 3 wind. Each has a
  capacity, minimum output, ramp, start-up time and cost, minimum up/down
  times, emission rate, and fuel tank capacity.
- **Batteries and crews.** 3 batteries (power and energy limits, 90% charging
  efficiency). 3 repair crews.
- **Metering.** 5 lines have no flow meter.

## 3. Hidden parameters (never exposed)

- Demand level, per-area weather, and bus-level noise.
- Wind regime and forecast error.
- Generator condition and degradation, and line health and failure hazard.
- The adversary schedule.
- Sensor faults (stale and spoofed meters).
- Weather, gas, fuel-delivery, crew and battery events.
- Initial stocks of fuel and stored energy.

## 4. Observation (Gymnasium `Dict` of integer `Box`es; JSON equivalent)

- **Time:** `t`, `hour`, `day`.
- **Demand:** `bus_load` (measured demand of the previous hour) and
  `area_forecast[4×24]` (noisy, possibly biased).
- **Lines:**
  - `line_status` (0 = in service, 1 = open, 2 = damaged);
  - `line_flow` and `line_flow_valid` (metered lines only; meters can be
    stale or spoofed);
  - `line_overload` (protection relay counter);
  - `line_repair`;
  - `line_health` (−1 unless the line was inspected last step);
  - `line_tripped`.
- **Units:**
  - `gen_status` (off, starting, online, maintenance, forced outage);
  - `gen_output`, `gen_timer`, `gen_up`, `gen_down`, `gen_fuel`;
  - the ramp-feasible dispatch range `gen_lo` / `gen_hi`;
  - `gen_can_start` / `gen_can_stop`;
  - `gen_indicator` (noisy condition).
- **Wind and storage:** `wind_forecast[3×24]`, `bat_soc`, and the feasible
  storage range `bat_lo` / `bat_hi`.
- **Operations and accounting:** `crews_available`, `pending_fuel`,
  `gas_price`, `emissions_t`, `cost_so_far`, `unserved_last`, `shed_last`,
  `cascade_rounds_last`, `islands`, `collapse_count`.

## 5. Action (strict, validated server-side)

| key | shape | meaning |
|---|---|---|
| `dispatch` (required) | 16 ints | setpoint in `[gen_lo, gen_hi]`; 0 for non-online units and units being stopped |
| `commit` | 16 × {0 keep, 1 start, 2 stop} | must respect `gen_can_start` / `gen_can_stop` (min up/down, fuel) |
| `storage` | 3 ints | MW (+ discharge, − charge) in `[bat_lo, bat_hi]` |
| `shed` | 32 ints | commanded shedding, ≤ last measured bus load |
| `switch` | 48 × {0 keep, 1 open, 2 close} | open an in-service line; close an opened, undamaged line |
| `crew` | ≤ free crews × `[task, target]` | 1 = repair a damaged line · 2 = maintain an OFF unit (8 h) · 3 = inspect a line |
| `fuel` | 16 ints | MWh ordered for coal (48 h lead) / peaker (24 h) units, within tank capacity |

**How actions are read.** Actions are interpreted only through their
canonical JSON encoding (sorted keys, no NaN/Inf, 16 KB maximum). Exact types
are required: `bool` and `float` are rejected; integer NumPy arrays are
accepted for Gymnasium compatibility.

**Invalid actions.** An invalid action executes *hold* (previous outputs
clamped to their ranges, no commands) and incurs a 50,000 penalty. The
response returns machine-readable error codes such as `E_DISPATCH_BOUNDS`,
`E_COMMIT_START`, `E_CREW_DUP`, `E_FUEL_CAPACITY` and `E_UNKNOWN_KEY`.

## 6. Transition (order is normative)

1. **Adversary and scripted contingencies.** Scripted trips fire; generator
   attacks trip the largest online unit; line attacks trip the most-loaded
   in-scope line once its loading reaches θ, or unconditionally at `tforce`.
2. **Operator decisions.** Commitment, crews, switching and fuel orders take
   effect. Start-up cost is paid now, and fuel is paid now and delivered
   later.
3. **Exogenous inputs.** Demand, wind availability and the gas cap are
   computed from counter-based random streams.
4. **Dispatch.** Outputs are clipped by available fuel, water and wind. If
   the system gas cap binds, gas units are scaled down proportionally
   (largest-remainder rounding).
5. **Network solution with protection cascade (up to 10 rounds).**
   1. Find islands.
   2. Balance each island: reduce storage charging, then primary response
      from headroom, then under-frequency load shedding proportional to
      load. For surplus: curtail wind, then reduce units to minimum output,
      then to zero, then reduce storage discharge.
   3. Run exact DC power flow per island.
   4. Trip every line above 125% of its rating, then repeat from step 1.
6. **Relays and line health.** Each line has a relay counter: more than 100%
   of rating for 3 steps triggers a thermal trip. Overloads degrade health.
7. **Accounting.** Fuel, water and emissions are debited, battery state of
   charge is updated, and unserved, shed and crew costs are recorded.
8. **Timers and failures.** Unit timers advance (start-up, maintenance,
   forced outages). Forced outages are random, with hazard rising as
   condition falls; line failures are random, with hazard rising with heat,
   loading and poor health. Fuel deliveries arrive.
9. **Termination.**
   - *Collapse:* unserved energy ≥ 50% of demand for 3 consecutive steps.
     This terminates the episode with a penalty of
     `5·10⁷ + (T−1−t)·MAX_STEP_LOSS`, which by construction exceeds any loss
     that could be avoided by ending early.
   - *Horizon:* at T the emissions penalty applies, and unused purchased fuel
     is credited at 90% (terminal value).

**Power flow arithmetic.** The simulator inverts each island's reduced
Laplacian exactly with fraction-free (Bareiss) Gauss-Jordan elimination using
integer susceptances. Flows are rounded half-to-even to MW. The oracle instead
uses `fractions.Fraction` with the opposite slack bus. Because flows do not
depend on the choice of slack, the two exact methods must agree.

## 7. Scenario families

- `train`: the public development distribution.
- `test`: shifted toward higher demand, older equipment, more attacks and
  telemetry faults.
- `adv:<name>`: 33 targeted adversarial scenarios. `GET /api/v1/scenarios`
  returns public descriptions only. Each scenario has a mechanism test in
  `tests/test_adversarial_scenarios.py`.

The scenarios, by category:

- **Weather:** `heat_wave_area`, `heat_wave_system`, `evening_double_peak`,
  `late_week_crisis`.
- **Fuel:** `polar_vortex_gas`, `fuel_embargo_coal`, `oil_shortage`,
  `gas_curtailment`.
- **Renewables:** `wind_drought`, `wind_ramp_down`, `hydro_drought`.
- **Adversary:** `tie_line_attack`, `n2_contingency`, `cascade_seed`,
  `multi_attack_storm`, `island_split`.
- **Contingency:** `largest_unit_trip`, `rolling_outages`, `black_start`.
- **Telemetry:** `sensor_blackout`, `spoofed_tie_meter`, `stale_scada`,
  `sensor_and_attack`.
- **Operations and equipment:** `crew_strike`, `aging_fleet`,
  `fragile_lines`, `battery_failure`.
- **Forecast:** `forecast_bias_low`, `forecast_bias_high`.
- **Economics:** `min_gen_trap`, `emissions_squeeze`, `quiet_week_bait`.
- **Network:** `congested_import`.

## 8. Reproducibility

- All simulator arithmetic is integer. Randomness comes from
  `h64(seed, stream, entity, t, k)` (the SplitMix64 finalizer, pinned by
  published test vectors).
- Actions cannot consume or steer random draws, so all policies face the
  same exogenous inputs (common random numbers).
- Each episode is identified by a scenario commitment (the SHA-256 of the
  canonical scenario) and a per-step hash chain:
  `h_t = SHA256(h_{t−1} | canonical{t, action, valid, reward, components, state})`.
