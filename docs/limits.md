# Safety limits and parameters: sources and decisions

Which value the system uses for each limit and parameter, where it comes from,
and what still has to be confirmed or fixed in the source documents.

**Sources**
- **[P]** Team A, *Test Parameters — Synthetic Well GSJ* v1.0 (Dec 2026)
- **[R]** *FIUBA Phase I Design Report*, Working Draft v2 (Dec 2026)

**Rule:** where [P] and [R] disagree, [R] wins. [P] §5 says its limits are
preliminary and are consolidated in [R] §6.5 (decision D-014).

The well parameters live in [`config/well_gsj.yaml`](../config/well_gsj.yaml). The limits
the supervisor enforces live in [`config/config.yaml`](../config/config.yaml).
[`tests/test_config_consistency.py`](../tests/test_config_consistency.py) recomputes every
derived limit from the well file, so a hand-edited number that no longer
matches the engineering calculation fails CI.

## Limits enforced by the safety supervisor

| Limit | Value used | [P] | [R] | Why this value |
|---|---|---|---|---|
| WOB set-point max | **95.6 kN** | 180 kN | 180 kN actuator, 95.6 kN buckling (§6.5-1) | Buckling governs: F_sin 119.5 kN / SF 1.25 |
| WOB rate | 5 kN/s | — | — | Unchanged (Team C to confirm) |
| RPM set-point max | **180 rev/min** | 180 | 0–200 top drive | Team A safety cap, inside the top-drive range |
| Flow set-point max | **2400 L/min** | 2600 | 2400 (Table 6.2) | Pump rating in [R] |
| Flow ramp | **150 L/min per s** | — | ≤ 150 (Table 6.2) | Surge/swab limit in [R] |
| Surface torque (trip) | **36.0 kN·m up to 120 rev/min, then 452.4 kW constant power (21.6 kN·m at 200)** | 28 kN·m flat | 36.0 → 21.6 soft cap (§6.5-2, Fig. 6.2b) | 90 % of the top-drive envelope; below the 61.4 kN·m twist-off limit |
| SPP (trip) | **28.0 MPa** | 28 | 31.0 pump rating | [P] cap leaves ~10 % margin under the [R] rating |
| Flow in, low (warning) | **1200 L/min**, only while drilling | 1400 | 1200 (§6.5-4) | Q_min = 1041 × SF 1.15. A warning, not a trip: stopping the pumps would make hole cleaning worse |
| ECD window (trip) | Pore pressure ≤ ECD ≤ min(Fg, shoe limit 1447.5 kg/m³) at the bit | Pp, Fg, shoe limit | §3.4, §6.1 | Kick / losses. Only if the server publishes an ECD signal |
| Stick-Slip Index | warning **0.8**, critical **1.0** (critical makes the controller mitigate) | 0.8 / 1.0 | "0.5–1.0 moderate, ≥ 1.0 stick-slip" (§3.3) | [P] thresholds. Computed from bit RPM over a 10 s window (every 5 Hz subscription sample); if bit RPM is not available, surface-torque oscillation is used instead |
| Watchdog | **3.0 s** | 3.0 | — | Only source |
| OPC UA link silent (trip) | **3.0 s** (`link.timeout_s`); round trip > 250 ms = warning | — | — | Same value as the loop watchdog. A probe has 0.5 s to answer, so one cycle still fits in 1 s |
| Drilling interlock | Drilling enabled only after flow in ≥ **1200 L/min** for **5 s** (start gate) | — | Q_min (§6.5-4) | Circulation established before weight on bit (D-024) |
| Safe state | Drilling off, WOB 0, RPM 0, **1500 L/min** | — | "lift off bottom, keep minimum circulation" (§3.5) | Kept above Q_min. Lifting off bottom is pending (D-007) |

Every measurement limit has a persistence (`persist_s`), so a single noisy sample
does not trip the system.

## Parameters chosen where the documents disagree

| Parameter | Used | [P] | [R] | Note |
|---|---|---|---|---|
| Formation aggressiveness a_f (layers 1–4) | **0.75 / 0.65 / 0.50 / 0.60** | 0.85 / 0.70 / 0.55 / 0.65 | 0.75 / 0.65 / 0.50 / 0.60 (Table 6.4) | Table 6.4 (ROP, TOB, MSE) is computed with the [R] values |
| DLS max | **5.0 °/30 m** | 6.0 | 5.0 (§6.5-4) | Lubinski fatigue 5.50 / SF 1.10. Not enforced yet (no survey data) |
| Nominal flow | **1800 L/min** | — | 1800 (§6.5-4) | Example controller set-point |

## Not enforced yet (no signal or set-point available)

| Limit | Value [R] | What is missing |
|---|---|---|
| Hookload max | 2200 kN | No hoisting set-point; hookload is only logged |
| ROP cap | 60 m/h | No feed-rate set-point |
| MPD choke backpressure | 2.86 MPa (MAASP 3.15 / SF 1.10) | No choke set-point |
| DLS | 5.0 °/30 m | No inclination/azimuth signals yet |
| Downhole WOB / TOB | — | MSE is computed with the WOB set-point and surface torque ("surface MSE") |

## To fix in the documents (for Teams A and B)

1. **[P] §2 and §6, a_f:** update to 0.75 / 0.65 / 0.50 / 0.60, or recompute [R] Table 6.4.
2. **[P] §5, hard caps:** align with [R] §6.5: WOB 95.6 kN, torque 36.0 kN·m with
   constant-power derating, flow 1200–2400 L/min, DLS 5.0 °/30 m. If [P]'s 28 kN·m
   flat torque cap is meant to stay, [R] Table 6.5 has to say so.
3. **[R] §6.2 vs [P] §3, flow range:** 1200–2400 ([R]) vs 1400–2600 ([P]).
4. **[R] p. 32, "VERIFICAR QUE LOS TOPES COINCIDAN":** these tables are the answer.
5. **[R] §3.3 vs [P] §5, SSI:** state whether 0.8 is the warning threshold (as in [P])
   or whether "moderate" starts at 0.5.
