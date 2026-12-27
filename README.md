<div align="center">

# QueueSense v2.0

Adaptive signals for Indian intersections that check for space beyond the crossing before releasing a queue.

[![CI](https://github.com/Nimit15/QueueSense/actions/workflows/ci.yml/badge.svg)](https://github.com/Nimit15/QueueSense/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-35658a)
![React 19 + Three.js](https://img.shields.io/badge/React_19-Three.js-155e75)
![Eclipse SUMO](https://img.shields.io/badge/Eclipse-SUMO-326340)
![IRC references](https://img.shields.io/badge/IRC%3A93_%26_SP%3A88-reference-755220)
[![License MIT](https://img.shields.io/badge/License-MIT-09624f)](LICENSE)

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

## Why QueueSense Exists

At rush hour in Noida and South Delhi, a green light can send a line of cars into a junction with nowhere to go. When the side road gets its turn, a bus is still across the yellow box. Both queues lose a cycle.

QueueSense asks a second question after counting the queue. Can the road ahead take the next few vehicles? The demo lets you watch two junctions answer it under the same demand.

## How It Works

**See → Decide → Protect → Prove**

```mermaid
flowchart LR
  A[Camera health and traffic counts] --> B[Approach demand and exit occupancy]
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

The selector discounts a movement as its receiving road fills. It can hold a queue even when that approach has the most demand. The watchdog checks timing and the software malfunction management unit (MMU) checks the signal heads before a command takes effect.

## Built for Indian Roads & Traffic Police

- **Amber and crossing clearance.** The ending arms count down five seconds of amber. Red arms show no countdown. After two seconds of all-red, a vehicle still inside the box can buy up to three more seconds, one at a time. Pedestrians already crossing finish during flashing clearance.
- **Self-calibrating flow.** The live model smooths observed vehicles and occupied lane-metres leaving each arm. The four-second fill forecast uses the measured outflow. The next junction estimates arrival from platoon speed and discharge headway.
- **Emergency priority.** The downstream junction clears first. A detection can disappear for 1.5 seconds without losing priority. Earlier estimated arrival wins competing requests, with a stable route order for ties.
- **Three levels of recovery.** A neighbour can cover a missing view of the same link. Unusable camera data or a worker failure calls up a fixed timer. A simulated full stop or critical interlock fault clears active greens through amber and all-red before synchronized 1 Hz flashing amber. Restore starts with all-red. Cold boot starts with three seconds of flashing amber.
- **Officer controls.** Open **Details → Manual & Safety** to hold all-red, request a phase, restart a camera or test a full stop. The incident log belongs to the current run.

IRC:93 and SP:88 are design references. This is a simulator. A real processor or power failure would need independent hardware protection. The software checks do not establish field certification.

## Verified Benchmarks

These are the [saved SUMO experiments](results/v2_verified/benchmark_summary.json) from before the Phase 8 changes. The screenshots show separate live simulations. The 360-run matrix spans six policies, five scenarios and twelve seeds. Each run covers 3,600 seconds with a 300-second warmup. Wait includes unfinished trips departing after warmup. Arrivals count completed trips after warmup. One box-lock step is one junction-second. Paired deltas use QueueSense minus baseline.

### Bottleneck · training seeds 42–51

| Controller | Mean wait (s) | P95 wait (s) | Arrivals | Box-lock steps | Max spillback (s) |
|---|---:|---:|---:|---:|---:|
| A · Fixed time | 95.75594015512404 | 331.515 | 3772.7 | 1185.7 | 51.6 |
| B · Actuated | 111.65149148858163 | 385.515 | 3657.1 | 1515.0 | 121.7 |
| C · Queue pressure | 84.97259485284702 | 254.85 | 3754.6 | 2731.5 | 172.5 |
| D1 · Gate disabled | 84.97259485284702 | 254.85 | 3754.6 | 2731.5 | 172.5 |
| D2 · Binary gate | 108.13434872304556 | 372.6 | 3754.4 | 940.7 | 80.5 |
| S · QueueSense | 99.45094286583766 | 347.92499999999995 | 3725.1 | 522.2 | 76.9 |

**The Pareto tradeoff.** Queue pressure and the disabled gate tie for the shortest mean wait. QueueSense records the fewest blocked junction-seconds. Compared with queue pressure, that costs about 14.48 seconds of mean wait. Fixed timing has the shortest maximum continuous spillback here.

<details>
<summary>All five scenarios averaged across training seeds</summary>

| Controller | Mean wait (s) | P95 wait (s) | Arrivals | Box-lock steps | Max spillback (s) |
|---|---:|---:|---:|---:|---:|
| A · Fixed time | 46.21246531968411 | 162.17099999999996 | 3015.3599999999997 | 403.62 | 33.12 |
| B · Actuated | 58.38510613234482 | 203.12899999999996 | 2982.62 | 668.06 | 70.5 |
| C · Queue pressure | 41.288230063148845 | 130.52499999999998 | 3009.1400000000003 | 846.04 | 81.46000000000001 |
| D1 · Gate disabled | 41.288230063148845 | 130.52499999999998 | 3009.1400000000003 | 846.04 | 81.46000000000001 |
| D2 · Binary gate | 47.17344938697356 | 168.27899999999997 | 3009.48 | 321.65999999999997 | 46.5 |
| S · QueueSense | 45.898833559317495 | 169.92699999999996 | 2995.7200000000003 | 199.04000000000002 | 45.86 |

</details>

### Held-out seeds 52–53

| Scenario | C wait (s) | S wait (s) | C locks | S locks | C max spillback (s) | S max spillback (s) |
|---|---:|---:|---:|---:|---:|---:|
| light | 12.809734869231821 | 13.164201355607284 | 1.0 | 0.0 | 8.5 | 7.0 |
| balanced | 14.272674955149977 | 13.431110583439981 | 10.0 | 13.0 | 34.0 | 26.5 |
| uneven | 34.335923615164525 | 32.37480353199029 | 126.5 | 78.5 | 45.5 | 43.5 |
| bottleneck | 81.59220883475567 | 99.85225932125842 | 2670.0 | 499.0 | 206.0 | 80.5 |
| surge | 61.4030893684314 | 72.25375472130554 | 1289.0 | 329.5 | 197.5 | 70.5 |

The held-out bottleneck and surge preserve the wait penalty. Balanced demand also shows a small increase in box-lock time.

### Emergency and stalled vehicles

[SUMO emergency flush](results/v2_verified/emergency_flush_summary.json) on the bottleneck, seeds 42–46, 1,200 s per run.

| Policy | Ambulance transit (s) | Wait (s) | Cross-street recovery (s) | Violations |
|---|---:|---:|---:|---:|
| No preemption | 288.8 | 157.4 | 30.2 | 0.0 |
| Local preemption | 286.6 | 165.6 | 24.2 | 0.0 |
| Downstream flush | 272.4 | 148.6 | 9.6 | 0.0 |

In the [180 s stalled-bus test](results/v2_verified/stalled_bus_summary.json), fixed timing, C and S averaged 40.8, 31.2 and 39.4 box-lock steps respectively. C performed best on that measure.

### Counterfactual shadow mode

[Replay](results/v2_verified/shadow_replay_summary.json) evaluates one decision at a time on observed baseline states. Avoided green is a counterfactual estimate in junction-seconds. It does not measure drivers' time savings.

| Scenario | A wasted | A avoidable | C wasted | C avoidable |
|---|---:|---:|---:|---:|
| light | 0.2 | 0.2 | 0.0 | 0.0 |
| balanced | 8.7 | 8.7 | 11.1 | 0.0 |
| uneven | 53.2 | 52.2 | 114.7 | 1.9 |
| bottleneck | 1185.7 | 1074.7 | 2731.5 | 1837.9 |
| surge | 770.3 | 702.1 | 1372.9 | 880.1 |

### ONNX vision and weather resilience

[UVH-26 calibration](results/v2_verified/vision_calibration.json) used 140 frames, four CPU threads and 640 × 640 input. Timing includes preprocessing through non-maximum suppression and excludes decoding and region analysis.

| Engine | CPU ms/frame |
|---|---:|
| PyTorch | 183.10868999978993 |
| ONNX | 130.02295499941934 |

The detector classified 18 of 19 blocked examples correctly and called one clear. All 140 blackouts, 140 blurred frames and 140 stale frames returned unknown.

| [Weather and camera diagnostics](results/v2_verified/weather_resilience.json) | Correct / 40 | Accuracy |
|---|---:|---:|
| Clear | 40 | 1.0 |
| Haze | 40 | 1.0 |
| Rain | 37 | 0.925 |
| Night | 40 | 1.0 |
| Whiteout | 40 | 1.0 |
| Freeze | 40 | 1.0 |

These are synthetic corruptions of UVH-26 validation images. Whiteout false-clear rate was 0.0%.

### Physical SUMO passport

[8/8 checks passed](results/v2_verified/passport_sumo_v3.json) on the v3 network model, covering topology, signal timing, hysteresis, watchdog response, unknown readings, junction isolation, emergency flush and decision receipts.

## Cost estimates

The [project BOM](configs/bom.json) estimates **₹0 incremental software cost** on existing ICCC servers or **₹38,000 per junction** for an edge box. The **₹1.64 Cr** legacy ATCS estimate covers a turnkey system. These scopes differ, so the figures cannot establish procurement savings. Budget separately for integration, hosting and maintenance.

## Quick Start

From the repository root in PowerShell 7, use Python 3.12 and Node 22.12 or later. Stop Vite before building.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
cd frontend && npm ci && npm run build
cd ..
.\scripts\start_lan_demo.ps1
```

Open [the desktop demo](http://127.0.0.1:8000) or the printed phone URL on the same trusted Wi-Fi. Everyone shares the simulation and controls. Press Ctrl+C to stop.

Try **Road Blocked → Compare Side-by-Side**. Space toggles playback, C compares, T changes lighting, R resets and 1–6 select the dock actions in order. Both policies run at 20 Hz. Road Blocked warms up for 25 simulated seconds and Peak Rush for 28. Displayed wait includes queued vehicles and trips completed in the last minute. The savings chip compares blocked crossings first, then throughput and estimated idle fuel.

### Deploy

```sh
docker build -t queuesense .
docker run --rm -p 8000:8000 queuesense
```

For Render, use the [Docker blueprint](render.yaml). Keep the single FastAPI worker behind access controls on a public network. For Vercel, set the root to `frontend`, build with `npm run build` and publish `dist`. Static hosting runs the lightweight browser model and bundled reports. Live fault injection and the server incident log require FastAPI.

### Verify

```powershell
.\.venv\Scripts\python.exe scripts/sync_frontend_benchmarks.py
.\.venv\Scripts\python.exe -m pytest tests/ -v
.\.venv\Scripts\python.exe -m ruff check src/ scripts/ tests/
```

CI builds the client before testing. Camera replay and detector parity need local recordings, images and weights. The committed JSON reports and network XML support the integrity checks without running SUMO.
