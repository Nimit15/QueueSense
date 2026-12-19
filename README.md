# QueueSense

A queue is growing at a red light, but the road on the other side is already full. Giving that queue a longer green could leave vehicles stranded in the middle of the junction. **QueueSense checks whether traffic has somewhere to go.**

Nimit Sharma · SEVA First Innovation Challenge 2026 · Category II

![QueueSense traffic command centre](results/dashboard_viewport.png)

[Controller logic](src/queuesense/controllers/queuesense.py) · [Scenario results](results/benchmark_final/) · [Dashboard API](src/queuesense/dashboard/app.py)

## What changes when an exit fills up?

A pressure controller ranks approaches using queue length, waiting time and arrivals. QueueSense adds a downstream gate to that decision. The selector tracks conditions across four states — clear, elevated risk, blocked and unknown. Hysteresis makes the controller less likely to switch back and forth when readings hover near a threshold.

| Compare | What the experiment asks |
|---|---|
| A · fixed time vs B · actuated | How much does reacting to gaps in traffic help? |
| C · pressure vs D · QueueSense | What changes when the controller considers the receiving road? |
| D1 · gate disabled vs D2 · gate without hysteresis | What does the gate alone contribute? |
| D2 vs D | Does keeping state between readings help? |
| S · [context-aware selector](src/queuesense/controllers/selector.py) | How should a junction respond to uncertain capacity? |

## Inspect a run

Use a fresh Python environment from the project root. The dashboard needs FastAPI and Uvicorn in addition to the simulation and vision dependencies.

```sh
python -m pip install -r requirements.txt
python -m pip install fastapi "uvicorn[standard]"
python -m pip install -e .
python run_command_center.py --host 127.0.0.1 --port 8000
```

Open the [command centre](http://127.0.0.1:8000/). Compare the [current state](http://127.0.0.1:8000/api/state) with the [selector receipts](http://127.0.0.1:8000/api/selector/receipts) to see the inputs and decisions separately. The [benchmark endpoint](http://127.0.0.1:8000/api/benchmark) exposes recorded comparisons.

## Reproduce the selector experiment

Install Eclipse SUMO separately and put its binaries on your PATH. The original project used SUMO 1.28.0. Run the following from a working copy where generated results can be written.

```sh
sumo --version
python -m pytest tests/ -q
python scripts/run_stage5_selector_benchmark.py
python scripts/validate_stage5_benchmark.py
```

Compare the same scenario and seed across controllers. Check [throughput](results/benchmark_final/arrived_cumulative.png) alongside [east–west spillback](results/benchmark_final/spillback_ew.png). A shorter queue on one approach can mean traffic has simply moved elsewhere.

![Cumulative arrivals across the recorded simulation](results/benchmark_final/arrived_cumulative.png)

## Beyond simulation

The [vision pipeline](src/queuesense/vision/) estimates traffic from video. [Shadow replay](src/queuesense/shadow/replay.py) and the [junction audit](src/queuesense/shadow/passport.py) support offline evaluation. Simulation results alone cannot establish readiness for public-road signal control.

## Research credits

- **UVH-26 Dataset:** IISc AIM — used under academic research license
- **BMD-45:** Referenced for citation only (not downloaded — 153 GB)
- **IRC Codes:** 106 (PCU), SP:41 (Design), SP:88 (Signal Design) — Indian Roads Congress
- **C-DAC Wi-TraC / CoSiCoSt:** Referenced for brownfield cabinet interface compatibility
- **SUMO:** Eclipse SUMO 1.28.0 (EPL-2.0)
