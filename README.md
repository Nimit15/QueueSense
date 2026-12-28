<div align="center">

# QueueSense

Smart traffic light software for Indian roads — uses existing street cameras to clear empty-road delays, stop crossing blockages, speed up ambulances, and stay safe in fog or outages.

[![CI](https://github.com/Nimit15/QueueSense/actions/workflows/ci.yml/badge.svg)](https://github.com/Nimit15/QueueSense/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-35658a)
![React 19 + Three.js](https://img.shields.io/badge/React_19-Three.js-155e75)
![Eclipse SUMO](https://img.shields.io/badge/Eclipse-SUMO-326340)
![IRC:93 & SP:88](https://img.shields.io/badge/IRC%3A93_%26_SP%3A88-reference-755220)
[![License MIT](https://img.shields.io/badge/License-MIT-09624f)](LICENSE)

[Live Demo](https://queuesense-nine.vercel.app/) · [Overview](#overview) · [Safety](#safety) · [Benchmarks](#benchmarks) · [Architecture](#architecture) · [Quick Start](#quick-start) · [Deploy](#deploy)

</div>

![Road Blocked at the same simulation time. Fixed timing recorded 17 blocked crossings and QueueSense recorded zero.](docs/media/showcase-split-compare.jpg)

<table>
<tr><th>Night Emergency</th><th>Flashing Amber Fail-Safe</th><th>Mobile Split Compare</th></tr>
<tr>
<td width="42%"><a href="docs/media/showcase-night-ambulance.jpg"><img alt="Ambulance corridor in rain at night" src="docs/media/showcase-night-ambulance.jpg"></a></td>
<td width="42%"><a href="docs/media/showcase-failsafe-amber.jpg"><img alt="Flashing amber with the officer controls and incident log" src="docs/media/showcase-failsafe-amber.jpg"></a></td>
<td width="16%" align="center"><a href="docs/media/showcase-mobile-split.jpg"><img width="100" alt="Stacked portrait comparison" src="docs/media/showcase-mobile-split.jpg"></a></td>
</tr>
</table>

## Overview

QueueSense is adaptive traffic signal software designed to run on the pole cameras cities already own. Instead of relying on buried road loops or fixed countdown clocks, it watches both the waiting queue and the open space beyond the crossing — giving green time only when traffic can actually move through.

Open the [interactive 3D corridor](https://queuesense-nine.vercel.app/) to put QueueSense side by side against a standard **30 s fixed-time signal** under identical traffic. You can switch weather, trigger a road blockage, stall a bus, knock out a camera, or dispatch an ambulance and watch how both controllers respond in real time.

### Why QueueSense Exists

Anyone who drives through Noida, Delhi, or Bengaluru at rush hour knows the two ways a dumb timer fails:

- **Empty-road delays.** A fixed `30 s` light stays green on an empty approach while a full lane sits idle on the cross-street.
- **Box lock at the crossing.** Even when a road is backed up to the next junction, a timer releases more vehicles into the yellow box. When the light changes, a bus or auto-rickshaw is stranded across the center, and neither direction can move for the rest of the cycle.

QueueSense checks for both conditions before changing a light. If the active road clears out, it yields immediately after a short safety floor. If the road ahead is full, it holds traffic behind the stop-line so the crossing stays open.

### How It Works

<table>
<tr>
<td width="50%" valign="top">
<strong>1 · See (Existing Cameras)</strong><br>
Reads traffic from standard junction cameras, weights mixed Indian vehicles accurately (two-wheelers, autos, cars, and buses), checks camera health continuously, and enhances dark, hazy, or rainy frames automatically.
</td>
<td width="50%" valign="top">
<strong>2 · Decide (Open-Space Lookahead)</strong><br>
Before turning a light green, QueueSense checks if the exit box and downstream road can actually take more vehicles over the next 4 seconds. When a green lane empties out while a cross-street is waiting, it gaps out immediately after a brief <code>2.0 s</code> anti-flicker floor.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>3 · Protect (Zero-Delay Box Safety)</strong><br>
Every change passes through a software safety guard that forbids conflicting greens and runs a crisp <code>3.0 s</code> amber countdown (<code>3..2..1</code>). When the crossing box is empty, traffic releases immediately with zero dead delay. If a late vehicle is still inside, protective all-red holds briefly until it clears.
</td>
<td width="50%" valign="top">
<strong>4 · Prove (Receipts & Replay)</strong><br>
Every signal decision and safety event is recorded with a clear audit trail for shadow replay and inspection. In Split Compare, the Normal Signal pane runs an independent <code>30 s</code> fixed timer while QueueSense runs strictly in its own lane — no leaked badges, no shared state.
</td>
</tr>
</table>

### Built for Indian Roads

- **Mixed-traffic aware:** Treats a motorbike, an auto-rickshaw, a sedan, and a city bus differently when measuring real queue load.
- **Stops yellow-box spillback:** Holds releasing traffic back when the exit lane is jammed so cross-streets keep flowing instead of gridlocking.
- **Clears a path for ambulances:** Flushes the downstream junction first so emergency vehicles get a continuous green corridor without trapping cross-street traffic for minutes.
- **Handles broken-down buses:** Smoothly guides approaching vehicles around a stalled bus and rebalances green time across both junctions.
- **Stays safe in fog and outages:** Falls back smoothly from neighbor-camera assistance to a fixed safe backup timer — and if needed, synchronized flashing amber — without leaving junctions dark or conflicted.
- **No road cutting required:** Built to sit on existing ICCC servers or a compact edge box connected to pole cameras already on the street.

<details>
<summary>Engineering standards &amp; technical references</summary>

- **Traffic &amp; safety references:** `IRC:93` (signal design &amp; amber/clearance principles), `IRC:106` (PCU weights for mixed Indian traffic), `SP:88` (road safety engineering), and `NEMA TS2` conflict-monitoring concepts.
- **Simulation &amp; validation:** Eclipse `SUMO` (multi-seed, multi-scenario benchmarks plus physical v3 readiness passport) alongside the live 20 Hz 3D corridor simulator.
- **Vision &amp; edge inference:** `UVH-26` vehicle detection exported to `ONNX` for CPU-friendly edge deployment, with `CLAHE`/gamma image enhancement and frame-health diagnostics.
- **Auditability:** Append-only decision receipts and incident logs persisted in `SQLite WAL` for replay, inspection, and counterfactual shadow analysis.

</details>

## Safety

Engineering standards such as IRC:93, IRC:106, and SP:88 are design references. QueueSense is a software simulator; any real-world deployment requires independent certified hardware protection for processor or power failures.

- **Crisp 3.0 s amber countdown.** Ending movements show a clear `3..2..1` amber countdown before red. Fixed green/red countdown clocks appear only on the **Normal Signal** (`30 s` fixed timer) comparison pane.
- **Box-aware zero-delay clearance.** The moment the `3.0 s` amber ends, QueueSense checks the yellow crossing box. If it is clear, the waiting direction gets green immediately (`0.0 s` dead delay). If a late vehicle is still inside the box, protective all-red holds in `0.5 s` steps (up to `2.0 s` max) until the crossing empties.
- **Instant empty-road gap-out.** In QueueSense, an active green with no waiting or approaching vehicles within `30 m` yields immediately after a minimal `2.0 s` anti-flicker floor whenever a cross-street has traffic waiting.
- **Pedestrian clearance.** Walk and flashing clearance complete (`7.0 s` + `5.0 s`) before opposing traffic releases.
- **Emergency downstream flush.** Downstream junction J2 clears first. Detections survive a brief `1.5 s` dropout without losing priority; earlier estimated arrival wins competing requests.
- **Officer controls.** Open **Details → Manual & Safety** to hold all-red, request a phase, trigger auto-recovery, or test a synchronized full stop. Controls bind strictly to QueueSense so the Normal Signal comparison stays untouched.

### 3-Tier Fail-Safe

| Tier | Health Mode | Trigger | Behavior | Recovery |
|---|---|---|---|---|
| **Tier 1** | `PEER_ASSISTED` | Local link view lost while neighbor shares the same `link_id` | Uses neighbor observation (`age <= 3.0 s`) to stay adaptive | Resumes local view when restored |
| **Tier 2** | `BACKUP` | Worker crash/hang, dense fog whiteout, or invalid camera data (3 bad frames) | Isolates camera worker and switches to fixed-time backup | Auto-recovers after 3 consecutive healthy frames |
| **Tier 3** | `FLASHING_AMBER` | Simulated full stop or critical software MMU interlock trip | Clears greens safely through amber and box-aware all-red, then synchronized 1 Hz flashing amber | Explicit restore through all-red first |

## Benchmarks

Saved [SUMO experiments](results/v2_verified/benchmark_summary.json) (historical pre-Phase 8 runs using the original `5 s` amber / `2 s` all-red reference profile) span **360 runs**: six policies, five scenarios, and twelve seeds (`3,600 s` duration, `300 s` warmup). Wait includes unfinished trips departing after warmup; arrivals count completed trips after warmup; one box-lock step is one junction-second; paired deltas use QueueSense minus baseline.

### Bottleneck · training seeds 42–51

| Controller | Mean wait (s) | P95 wait (s) | Arrivals | Box-lock steps | Max spillback (s) |
|---|---:|---:|---:|---:|---:|
| A · Fixed time | 95.75594015512404 | 331.515 | 3772.7 | 1185.7 | 51.6 |
| B · Actuated | 111.65149148858163 | 385.515 | 3657.1 | 1515.0 | 121.7 |
| C · Queue pressure | 84.97259485284702 | 254.85 | 3754.6 | 2731.5 | 172.5 |
| D1 · Gate disabled | 84.97259485284702 | 254.85 | 3754.6 | 2731.5 | 172.5 |
| D2 · Binary gate | 108.13434872304556 | 372.6 | 3754.4 | 940.7 | 80.5 |
| S · QueueSense | 99.45094286583766 | 347.92499999999995 | 3725.1 | 522.2 | 76.9 |

**Pareto tradeoff:** Queue pressure (C) and the disabled gate (D1) tie for the shortest mean wait. QueueSense (S) records the fewest blocked junction-seconds (`522.2` vs `2731.5`, an **80.9% reduction** vs C) and shorter peak spillback (`76.9 s` vs `172.5 s`). Compared with C, that costs `14.478348012990637 s` of mean wait. Fixed timing has the shortest maximum continuous spillback (`51.6 s`) on this scenario.

<details>
<summary>Full 6-controller SUMO matrix (all 5 scenarios averaged, training seeds 42–51)</summary>

| Controller | Mean wait (s) | P95 wait (s) | Arrivals | Box-lock steps | Max spillback (s) |
|---|---:|---:|---:|---:|---:|
| A · Fixed time | 46.21246531968411 | 162.17099999999996 | 3015.3599999999997 | 403.62 | 33.12 |
| B · Actuated | 58.38510613234482 | 203.12899999999996 | 2982.62 | 668.06 | 70.5 |
| C · Queue pressure | 41.288230063148845 | 130.52499999999998 | 3009.1400000000003 | 846.04 | 81.46000000000001 |
| D1 · Gate disabled | 41.288230063148845 | 130.52499999999998 | 3009.1400000000003 | 846.04 | 81.46000000000001 |
| D2 · Binary gate | 47.17344938697356 | 168.27899999999997 | 3009.48 | 321.65999999999997 | 46.5 |
| S · QueueSense | 45.898833559317495 | 169.92699999999996 | 2995.7200000000003 | 199.04000000000002 | 45.86 |

**Per-scenario box-lock steps (training seeds 42–51):**

| Scenario | A · Fixed time | C · Queue pressure | S · QueueSense |
|---|---:|---:|---:|
| light | 0.2 | 0.0 | 0.0 |
| balanced | 8.7 | 11.1 | 12.3 |
| uneven | 53.2 | 114.7 | 113.0 |
| bottleneck | 1185.7 | 2731.5 | 522.2 |
| surge | 770.3 | 1372.9 | 347.7 |

**Surge training seeds 42–51 (C vs S):** C recorded `1372.9` box-lock steps, `167.3 s` max continuous spillback, and `59.48931337211796 s` mean wait. S recorded `347.7` box-lock steps (**74.7% fewer**), `75.3 s` max continuous spillback, and `71.87471683946544 s` mean wait.

</details>

<details>
<summary>Held-out seeds 52–53</summary>

| Scenario | C wait (s) | S wait (s) | C locks | S locks | C max spillback (s) | S max spillback (s) |
|---|---:|---:|---:|---:|---:|---:|
| light | 12.809734869231821 | 13.164201355607284 | 1.0 | 0.0 | 8.5 | 7.0 |
| balanced | 14.272674955149977 | 13.431110583439981 | 10.0 | 13.0 | 34.0 | 26.5 |
| uneven | 34.335923615164525 | 32.37480353199029 | 126.5 | 78.5 | 45.5 | 43.5 |
| bottleneck | 81.59220883475567 | 99.85225932125842 | 2670.0 | 499.0 | 206.0 | 80.5 |
| surge | 61.4030893684314 | 72.25375472130554 | 1289.0 | 329.5 | 197.5 | 70.5 |

Held-out bottleneck and surge preserve the wait-vs-spillback tradeoff. Balanced demand shows a small box-lock increase (`13.0` vs `10.0`).

</details>

### Emergency flush, stalled bus, and shadow replay

[SUMO emergency flush](results/v2_verified/emergency_flush_summary.json) on bottleneck, seeds 42–46, `1,200 s` per run:

| Policy | Ambulance transit (s) | Wait (s) | Cross-street recovery (s) | Violations |
|---|---:|---:|---:|---:|
| No preemption | 288.8 | 157.4 | 30.2 | 0.0 |
| Local preemption | 286.6 | 165.6 | 24.2 | 0.0 |
| Downstream flush | 272.4 | 148.6 | 9.6 | 0.0 |

- **Stalled bus (`180 s`, uneven, seeds 42–46):** [stalled_bus_summary.json](results/v2_verified/stalled_bus_summary.json) recorded `40.8` (fixed), `31.2` (C), and `39.4` (S) average box-lock steps (`29.129325403319946 s`, `32.97188338275015 s`, and `29.514510928804146 s` mean wait). C performed best on box-lock steps in that run.
- **Shadow replay (junction-seconds, counterfactual one-step avoided green):** [shadow_replay_summary.json](results/v2_verified/shadow_replay_summary.json) — not realized driver time savings.

| Scenario | A wasted | A avoidable | C wasted | C avoidable |
|---|---:|---:|---:|---:|
| light | 0.2 | 0.2 | 0.0 | 0.0 |
| balanced | 8.7 | 8.7 | 11.1 | 0.0 |
| uneven | 53.2 | 52.2 | 114.7 | 1.9 |
| bottleneck | 1185.7 | 1074.7 | 2731.5 | 1837.9 |
| surge | 770.3 | 702.1 | 1372.9 | 880.1 |

<details>
<summary>Vision calibration, weather resilience, and SUMO v3 passport</summary>

[UVH-26 calibration](results/v2_verified/vision_calibration.json) used `140` frames (`uvh26`: 40, `chennai`: 20, `indiascene`: 20, `cctv`: 60), 4 CPU threads, `640 × 640` input (`UVH-26-MV-YOLOv11-S`, preprocess through NMS, excluding decode and ROI):

| Engine | CPU ms/frame |
|---|---:|
| PyTorch | 183.10868999978993 |
| ONNX | 130.02295499941934 |

ONNX FPS: `7.69094964811764`. Total detections: `3261`. Exit-box classification matched `18` of `19` blocked examples (1 called clear). Across `420` fault frames (`140` blackout, `140` blur, `140` stale), all `420` returned `UNKNOWN` (`0.0%` false-clear rate).

| [Weather & camera diagnostics](results/v2_verified/weather_resilience.json) | Correct / 40 | Accuracy |
|---|---:|---:|
| Clear | 40 | 1.0 |
| Haze | 40 | 1.0 |
| Rain | 37 | 0.925 |
| Night | 40 | 1.0 |
| Whiteout | 40 | 1.0 |
| Freeze | 40 | 1.0 |

Diagnostic mean latency: `1.7822620793594979 ms`. CLAHE/gamma enhancement mean latency: `19.409363557608263 ms`. Whiteout false-clear rate: `0.0%` (synthetic corruptions of UVH-26 validation images).

**Physical SUMO v3 passport:** [8/8 checks passed](results/v2_verified/passport_sumo_v3.json) (`topology`, `safety_timing`, `hysteresis`, `watchdog`, `unknown`, `isolation`, `emergency_flush`, `receipt`).

</details>

### Cost Estimates

The [project BOM](configs/bom.json) estimates **₹0 incremental software cost** on existing ICCC servers or **₹38,000 per junction** for an edge box, versus a **₹1.64 Cr** legacy turnkey ATCS estimate. Because those scopes differ, the figures cannot establish direct procurement savings. Budget separately for integration, hosting, and maintenance.

## Architecture

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full technical design:

- **See → Decide → Protect → Prove** pipeline and module mapping
- **Dual-Zone Predictive Lookahead** math (`lookahead_s = 4.0`, thresholds, hysteresis, capacity discount)
- **IRC:93 Amber & Dynamic All-Red Extension** rules
- **Software MMU conflict matrix** invariants and SUMO `.net.xml` import
- **3-Tier Fail-Safe state machine** diagram

```mermaid
flowchart LR
  A[Camera health and counts] --> B[Approach demand and exit occupancy]
  B --> C[J1 controller]
  B --> D[J2 controller]
  C <-->|Shared link and ambulance ETA| D
  C --> E[Watchdog and software MMU]
  D --> E
  E --> F[Signal heads and crosswalks]
  E --> G[Decision receipts and incidents]
  G --> H[Shadow replay]
  F --> I[Live 3D simulation or SUMO]
```

<details>
<summary>Repository tree</summary>

```text
QueueSense/
├── .github/workflows/ci.yml   # Node 24-native CI: frontend build, ruff, pytest
├── configs/
│   ├── bom.json               # Cost basis (INR)
│   └── experiment.yaml        # Safety, PCU, lookahead, and emergency settings
├── docs/
│   ├── ARCHITECTURE.md        # Pipeline, lookahead math, MMU, 3-tier fail-safe
│   └── media/                 # Showcase screenshots
├── frontend/                  # React 19 + Three.js + Zustand corridor viewer
│   ├── index.html             # SEO & OpenGraph metadata
│   ├── vercel.json            # Static SPA rewrite & immutable asset caching
│   └── src/
│       ├── components/        # Hud, ProofDrawer, CctvPipCard
│       ├── data/              # verifiedBenchmarks.json (bundled for static hosts)
│       ├── scene/             # CorridorScene, JunctionSignals, IndianFleet, Pedestrians
│       └── store/             # useCorridorStore, mirror (standalone Phase 8 simulator)
├── results/v2_verified/       # Committed SUMO, vision, weather, and passport JSON
├── scripts/
│   ├── start_lan_demo.ps1     # Local desktop + phone Wi-Fi launcher
│   ├── sync_frontend_benchmarks.py
│   └── ...                    # Benchmark, calibration, and network scripts
├── src/queuesense/
│   ├── agents/                # corridor, emergency, mmu_guard, watchdog, self_healing, vision
│   ├── api/                   # FastAPI + WebSocket bridge & CCTV replay
│   ├── controllers/           # selector, queue_pressure, actuated, fixed_time, ablation
│   ├── core/                  # config, incidents, pcu, state, topology
│   ├── shadow/                # replay, passport
│   ├── simulation/            # live_corridor (20 Hz), sumo_runner, incidents
│   └── vision/                # detector, health, roi, tracker
├── sumo/                      # network_v3, routes_v3, legacy networks preserved
├── tests/                     # Pytest suite (safety, MMU, API, artifacts, passport)
├── Dockerfile                 # Single-worker FastAPI container
└── render.yaml                # Render Docker blueprint
```

</details>

## Quick Start

From the repository root in **PowerShell 7**, using **Python 3.12** and **Node 22.12+**. Stop Vite before building.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
cd frontend; npm ci; npm run build
cd ..
.\scripts\start_lan_demo.ps1
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) or the printed LAN phone URL on the same trusted Wi-Fi. Press `Ctrl+C` to stop.

Try **Road Blocked → Compare Side-by-Side**. Keyboard shortcuts: `Space` play/pause, `C` compare, `T` day/night, `R` reset, `1–6` scenario dock buttons.

### Verify

```powershell
.\.venv\Scripts\python.exe scripts/sync_frontend_benchmarks.py
.\.venv\Scripts\python.exe -m pytest tests/ -v
.\.venv\Scripts\python.exe -m ruff check src/ scripts/ tests/
```

## Deploy

### Vercel (Standalone Interactive Demo)

Live deployment: [https://queuesense-nine.vercel.app/](https://queuesense-nine.vercel.app/)

1. Import this repository in Vercel.
2. Set **Root Directory** to `frontend`.
3. Keep Framework Preset as **Vite** (`npm run build` → `dist`).
4. `frontend/vercel.json` handles SPA rewrites and immutable caching for `/assets/*`.

Static deployments detect the absence of `X-QueueSense: live` and run the bundled browser simulator cleanly with an emerald **Interactive** status dot, zero WebSocket retry noise, and bundled `verifiedBenchmarks.json`.

### Docker & Render (Full FastAPI + Live CCTV Backend)

```sh
docker build -t queuesense .
docker run --rm -p 8000:8000 queuesense
```

For Render, use [render.yaml](render.yaml). Keep the single FastAPI worker behind access controls on a public network.
