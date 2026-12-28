# QueueSense v2 Architecture

QueueSense is an adaptive traffic signal controller for mixed Indian traffic that evaluates receiving-link capacity before releasing a queued approach. This document describes the implemented software pipeline, safety interlocks, and state transitions in `src/queuesense/` and `configs/experiment.yaml`.

> **Design reference disclaimer:** IRC:93, IRC:106, and SP:88 are engineering design references. QueueSense is a software simulator and research prototype; real intersection deployments require independent certified hardware conflict monitoring and field approval.

## 1. Pipeline: See → Decide → Protect → Prove

```mermaid
flowchart LR
  subgraph See
    A["Camera Frame / ROI"] --> B["Health & Weather Monitor"]
    B --> C["UVH-26 ONNX Detector (isolated process)"]
    C --> D["PCU Counts + Exit/Link Occupancy"]
  end
  subgraph Decide
    D --> E["Dual-Zone Predictive Lookahead"]
    E --> F["ContextAwareSelector (J1 / J2)"]
    F <-->|"Peer messages: SPILLBACK_WARN, EMERGENCY_FLUSH_REQ, GREEN_WAVE_HINT"| G["CorridorCoordinatorAgent"]
  end
  subgraph Protect
    F --> H["SafetyWatchdogAgent"]
    H --> I["SoftwareMMUGuard (Conflict Matrix)"]
    I --> J["Signal Heads & Crosswalks"]
  end
  subgraph Prove
    I --> K["DecisionReceipt + SQLite Incident Log"]
    K --> L["Shadow Replay & Passport Checks"]
  end
```

| Stage | Primary Modules | Responsibility |
|---|---|---|
| **See** | `vision/health.py`, `vision/detector.py`, `vision/roi.py`, `agents/self_healing.py`, `core/pcu.py` | Assess frame health (blackout, blur, whiteout fog, staleness), apply CLAHE/gamma enhancement in moderate haze/rain/night, run isolated UVH-26 detection, compute IRC:106 PCU weights and downstream box/link occupancy. |
| **Decide** | `controllers/selector.py`, `controllers/base.py`, `agents/corridor_agent.py`, `agents/emergency_agent.py` | Score approaches using queue pressure, discount or gate movements whose receiving road is filling or blocked, coordinate downstream emergency flushing and green-wave hints across junctions. |
| **Protect** | `agents/safety_watchdog.py`, `agents/mmu_guard.py`, `core/topology.py` | Enforce min/max green, fairness wait caps, pedestrian walk + clearance, 5 s amber, dynamic all-red extension, peer-assisted fallback, fixed-time backup timer, and conflict-matrix interlocking. |
| **Prove** | `core/state.py`, `core/incidents.py`, `shadow/replay.py`, `shadow/passport.py` | Emit immutable `DecisionReceipt` records, persist fault/override alerts to SQLite, run counterfactual shadow replay, and execute the 8-check physical SUMO topology passport. |

## 2. Dual-Zone Predictive Lookahead Math

Each approach `d` at a junction monitors two receiving zones beyond the stop box (`src/queuesense/core/state.py` & `controllers/selector.py`):

1. **Exit box zone** (`exit_box_occupancy`, $b_d \in [0, 1]$): occupied fraction of the immediate 15 m receiving section past the crossing.
2. **Downstream link zone** (`link_occupancy`, $\ell_d \in [0, 1]$): occupied fraction of the full receiving link between junctions or exiting the corridor.

To prevent releasing a queue right before the exit fills, QueueSense projects exit-box occupancy over horizon $H = 4.0\,\text{s}$ (`selector_v2.lookahead_s`) using smoothed inflow and measured outflow rates:

$$\hat{b}_d(t + H) = \operatorname{clip}\!\Big(b_d(t) + H \cdot (\text{inflow}_d - \text{outflow}_d),\; 0,\; 1\Big)$$

$$b_d^* = \max\!\big(b_d(t),\; \hat{b}_d(t + H)\big)$$

Outflow rates are smoothed exponentially with a 2 s half-life in `CorridorCoordinatorAgent.observe_flow`:

$$\alpha = 1 - 0.5^{\Delta t / 2}, \qquad r_k \leftarrow (1 - \alpha)\, r_k + \alpha \cdot \frac{\text{sample}}{\Delta t}$$

### Regime Hysteresis & Capacity Discount

Configured thresholds in `configs/experiment.yaml`:

| Parameter | Exit Box ($b_d^*$) | Receiving Link ($\ell_d$) |
|---|---:|---:|
| Clear threshold | `0.38` | `0.36` |
| Soft discount threshold | `0.48` | `0.44` |
| Block threshold | `0.60` | `0.54` |

- Escalation to `BLOCKED` is immediate when $b_d^* \ge 0.60$ or $\ell_d \ge 0.54$.
- Relaxation back to `CLEAR` requires both zones at or below their clear thresholds **and** holding at least `min_mode_persistence_steps = 2` ticks before releasing a restriction.
- When `BLOCKED`, movement capacity is `0`.
- When `ELEVATED_RISK`, capacity is discounted linearly by saturation and stalled-lane fraction:

$$s_d = \max\!\left(0,\; \frac{b_d^* - 0.38}{0.60 - 0.38},\; \frac{\ell_d - 0.36}{0.54 - 0.36}\right)$$

$$c_d = \big(1 - 0.55 \cdot s_d\big) \cdot \big(1 - 0.65 \cdot f_{\text{stall},d}\big)$$

Adjusted phase pressure is $P_{\text{adj}}(p) = P(p) \cdot \min_{d \in p} c_d$, compared against the active green with hysteresis margin `switch_hysteresis_margin = 0.021`.

### Emergency Downstream Flush

In `agents/emergency_agent.py`:
- Detections persist through a `1.5 s` dropout grace window.
- When competing legs request priority, earlier estimated arrival (`eta_s`) wins with deterministic leg ordering for ties.
- Downstream junction `J2` clears first (`EMERGENCY_FLUSH_REQ`) with lead time capped by `flush_lead_time_s = 18.0 s` computed from excess downstream queue discharge (`discharge_pcu_per_s = 1.0`).
- Upstream `J1` holds cross-traffic / releases only once downstream occupancy drops below `min_clear_exit_occupancy = 0.30` (or ETA reaches lead window), then broadcasts `GREEN_WAVE_HINT`.
- After ambulance passage, cross-streets receive a bounded recovery green proportional to accumulated wait (`post_recovery_boost_s = 15.0 s`).

## 3. IRC:93 Amber & Dynamic All-Red Extension

Implemented in `agents/safety_watchdog.py` with defaults in `configs/experiment.yaml`:

| Timing Parameter | Value | Rule |
|---|---:|---|
| `min_green_s` | `10.0 s` | Minimum vehicle green (extended to `12.0 s` when a pedestrian call is active: `7.0 s` walk + `5.0 s` clearance). |
| `max_green_s` | `60.0 s` | Hard cap on any continuous green phase. |
| `max_wait_fairness_s` | `90.0 s` | Forces transition reserving yellow + all-red + 1 s buffer before cross-street wait reaches 90 s. |
| `yellow_s` | `5.0 s` | Ending arms broadcast countdown `ceil(5 - elapsed)` clamped to `5..1`. Red arms broadcast no countdown (`null`). |
| `all_red_s` | `2.0 s` | Mandatory base all-red pause after yellow before the opposing green or flashing amber. |
| `max_all_red_extension_s` | `3.0 s` | After 2 s all-red, if `intersection_box_occupied` is true, extend all-red 1 s at a time (up to +3 s total, 5 s max all-red) and log `ALL_RED_EXTENDED`. |
| `startup_flash_s` | `3.0 s` | Cold boot starts in synchronized flashing amber before restoring through all-red. |

## 4. Software MMU Conflict Matrix

`agents/mmu_guard.py` enforces an indication-level interlock before any phase command reaches the simulator or signal output.

`core/topology.py` validates that every junction topology has:
- Symmetric conflict rows between distinct controlled heads (`m not in matrix[m]` and `m in matrix[other] <=> other in matrix[m]`).
- Non-empty, internally conflict-free `phase_groups`.
- Complete head coverage across `phase_groups` and `conflict_matrix`.
- Support for 3-way, 4-way, 5-arm presets, YAML definitions, and direct import from Eclipse SUMO `.net.xml` (`JunctionTopology.from_sumo`).

On every `SoftwareMMUGuard.apply(heads, t)` call, the guard rejects the command, sets `locked = True`, logs a `CRITICAL` `MMU_INTERLOCK` incident, and retains the last safe output if any invariant fails:

1. Non-finite or backward clock timestamp.
2. Energizing directly while in `FLASHING_AMBER` (must restore through `ALL_RED` first).
3. Unknown/missing head keys or indication outside `{"G", "Y", "R"}`.
4. Any pair of non-red heads present in each other's conflict set.
5. Non-red active set not matching an authorized `phase_group` or mixing colors (`G`/`Y`) within a group.
6. Transition skipping yellow (`G -> opposing G` or `G -> R`), short yellow (`age < 5 s`), skipped/short all-red (`age < 2 s`), or invalid restart (`R -> Y`).
7. Raw command bypassing the phase scheduler (`unauthorized=True`).

## 5. Three-Tier Fail-Safe State Machine

```mermaid
stateDiagram-v2
  [*] --> ColdBootFlash: "startup_flash_s = 3.0s"
  ColdBootFlash --> AllRedRestore: "restore()"
  AllRedRestore --> AdaptiveHealthy: "all-red >= 2.0s"

  state "Tier 0 · Normal Operation" as T0 {
    AdaptiveHealthy: "HEALTHY (Adaptive Selector)"
  }
  state "Tier 1 · Neighbor Sharing" as T1 {
    PeerAssisted: "PEER_ASSISTED (Same physical link_id)"
  }
  state "Tier 2 · Safe Backup" as T2 {
    FixedBackup: "BACKUP (Fixed-time timer)"
  }
  state "Tier 3 · Interlock Stop" as T3 {
    ClearingYellow: "YELLOW (5s countdown)"
    ClearingRed: "ALL_RED (2s + up to 3s extension)"
    FlashingAmber: "FLASHING_AMBER (1 Hz synced)"
  }

  AdaptiveHealthy --> PeerAssisted: "Local view lost; valid peer link_id"
  PeerAssisted --> AdaptiveHealthy: "Local view restored"
  PeerAssisted --> FixedBackup: "Peer lost or dense fog whiteout"
  AdaptiveHealthy --> FixedBackup: "3 bad frames / worker crash / whiteout"
  FixedBackup --> AdaptiveHealthy: "3 healthy frames + worker recovered"

  AdaptiveHealthy --> ClearingYellow: "System Stop or MMU trip"
  PeerAssisted --> ClearingYellow: "System Stop or MMU trip"
  FixedBackup --> ClearingYellow: "System Stop or MMU trip"
  ClearingYellow --> ClearingRed: "elapsed >= 5.0s"
  ClearingRed --> FlashingAmber: "box clear or +3s cap"
  FlashingAmber --> AllRedRestore: "Explicit restore requested"
```

- **Tier 1 (`PEER_ASSISTED`):** When one junction loses visibility of a shared link, `CorridorCoordinatorAgent` substitutes the neighbor's observation **only if** `peer.link_id == local.link_id`, telemetry age `<= 3.0 s`, and the peer itself is healthy and not isolated.
- **Tier 2 (`BACKUP`):** `SelfHealingSupervisor` isolates detector crashes, hangs (`timeout_s = 1.5 s`), or RSS breaches (`memory_mb = 1024`) in a spawned child process, immediately tripping `SafetyWatchdogAgent` into fixed-time fallback (`38 s` EW / `38 s` NS, `5 s` yellow, `2 s` all-red). After exponential backoff recovery and 3 consecutive healthy frames (`watchdog_recovery_frames = 3`), smart control resumes automatically. Dense fog whiteout always forces `UNKNOWN -> BACKUP` with zero false-clear guesses.
- **Tier 3 (`FLASHING_AMBER`):** A simulated full stop or critical MMU interlock trip clears active greens through 5 s amber and 2 s all-red (+ up to 3 s dynamic crossing extension) before locking both intersections into synchronized 1 Hz flashing amber. Returning to automatic control requires an explicit restore command that clears through all-red first.
