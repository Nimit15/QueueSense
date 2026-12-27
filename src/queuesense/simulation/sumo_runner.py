"""One-second closed loop. All sensor readings precede the applied interval."""

import csv
import json
import random
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from statistics import fmean

import numpy as np

from queuesense.agents.corridor_agent import CorridorCoordinatorAgent
from queuesense.controllers.actuated import ActuatedController
from queuesense.controllers.fixed_time import FixedTimeController
from queuesense.controllers.queue_pressure import QueuePressureController
from queuesense.controllers.queuesense_ablation import (
    BinaryGateController,
    GateOffController,
)
from queuesense.controllers.selector import ContextAwareSelector
from queuesense.core.config import load_config
from queuesense.core.pcu import queue_pcu
from queuesense.core.state import (
    GREENS,
    ApproachState,
    DownstreamObservation,
    Phase,
    Regime,
    TrafficState,
)
from queuesense.core.topology import JunctionTopology

RAW = Path("results/raw")
OUT = Path("results/v2_verified")
CONTROLLERS = {
    cls.controller_id: cls
    for cls in (
        FixedTimeController,
        ActuatedController,
        QueuePressureController,
        GateOffController,
        BinaryGateController,
        ContextAwareSelector,
    )
}
SCENARIOS = ("light", "balanced", "uneven", "bottleneck", "surge")
SIGNALS = dict(
    zip(Phase, ("GGrrGGrr", "yyrryyrr", "rrrrrrrr", "rrGGrrGG", "rryyrryy", "rrrrrrrr"))
)


def backend():
    try:
        import libsumo as sim
    except ImportError:
        import traci as sim
    return sim


def save(name, data):
    OUT.mkdir(exist_ok=True, parents=True)
    (OUT / f"{name}.json").write_text(
        json.dumps(data, indent=2, allow_nan=False) + "\n"
    )


def demand(scenario, seed, cfg, end):
    """Freeze arrival times and vehicle classes before any feedback."""
    root = ET.parse(Path(cfg.routes_dir) / f"{scenario}.rou.xml").getroot()
    rng = random.Random(seed)
    mix = root.find("vTypeDistribution")
    kinds = mix.get("vTypes").split()
    weights = list(map(float, mix.get("probabilities").split()))
    events = []
    for flow in root.findall("flow"):
        root.remove(flow)
        for t in range(int(flow.get("begin")), min(end, int(flow.get("end")))):
            if rng.random() < float(flow.get("probability")):
                events.append((t, flow.get("route"), rng.choices(kinds, weights)[0]))
    for t, route, kind in sorted(events):
        ET.SubElement(
            root,
            "vehicle",
            id=f"{kind}.{route}.{t}",
            depart=str(t),
            route=route,
            type=kind,
            departLane="best",
            departSpeed="max",
        )
    return root


def layout(sim, cfg):
    result = {}
    for j, links in cfg.receiving_links.items():
        groups = sim.trafficlight.getControlledLinks(j)
        result[j] = {}
        for d, out in links.items():
            lanes = [g[0] for g in groups if g[0][1][:-2] == out]
            assert len(lanes) == 2
            for index, group in enumerate(groups):
                if group[0] in lanes:
                    for green in GREENS:
                        assert (SIGNALS[green][index] == "G") == (d in green.directions)
            result[j][d] = (
                lanes[0][0][:-2],
                out,
                tuple("exit_box_" + a[1] for a in lanes),
                tuple(a[2] for a in lanes),
            )
    return result


def observe(sim, c, j, t, signal, roads, previous, stall, ev):
    approaches, down, spill = {}, {}, {}
    for d, (edge, out, boxes, internal) in roads.items():
        ids = set(sim.edge.getLastStepVehicleIDs(edge))
        arrivals = len(ids - previous.get(edge, set()))
        previous[edge] = ids
        waiting = [(v, w) for v in ids if (w := sim.vehicle.getWaitingTime(v)) > 0]
        waits = [w for _, w in waiting]
        counts = Counter(v.split(".")[0] for v, _ in sorted(waiting))
        approaches[d] = ApproachState(
            approach=d,
            queue_pcu=queue_pcu(counts, c) if counts else 0,
            vehicle_count=len(ids),
            arrival_rate=arrivals,
            mean_wait_s=sum(waits) / max(1, len(waits)),
            max_wait_s=max(waits, default=0),
            ambulance_present=ev and d == "west" and j == "J1",
            ambulance_tracked=ev and d == "west" and j == "J1",
        )
        box = min(1, max(map(sim.lanearea.getLastStepOccupancy, boxes)) / 100)
        link = sim.edge.getLastStepOccupancy(out)
        assert -1e-9 <= link <= 1 + 1e-9
        link = max(0, min(1, link))  # SUMO subtraction residue on empty edges
        down[d] = DownstreamObservation(
            link_id=out,
            exit_box_occupancy=box,
            link_occupancy=link,
            stalled_lane_fraction=0.5 if stall and out == "art_east_1" else 0,
        )
        # A standing queue in the first 45 m or a halted internal movement.
        spill[d] = any(map(sim.lanearea.getLastStepHaltingNumber, boxes)) or any(
            map(sim.lane.getLastStepHaltingNumber, internal)
        )
    return TrafficState(
        junction_id=j,
        sim_time_s=t,
        approaches=approaches,
        downstream=down,
        intersection_box_occupied=any(
            sim.lane.getLastStepVehicleNumber(lane)
            for _, _, _, internal in roads.values()
            for lane in internal
        ),
        active_phase=signal[0],
        phase_elapsed_s=signal[1],
    ), spill


def run(scenario, seed, key, incident="", duration=None):
    c = load_config()
    cfg = c.simulation
    assert cfg.step_length_s == 1
    end = duration or cfg.duration_s
    stem = f"{incident or scenario}_{seed}_{key}"
    RAW.mkdir(exist_ok=True, parents=True)
    route = RAW / f"{stem}.rou.xml"
    trip = RAW / f"{stem}.trip.xml"
    ET.ElementTree(demand(scenario, seed, cfg, end)).write(route)
    sim = backend()
    sim.start(
        [
            "sumo",
            "-n",
            cfg.network,
            "-a",
            str(Path(cfg.network).with_name("detectors.add.xml")),
            "-r",
            str(route),
            "--seed",
            str(seed),
            "--no-step-log",
            "--no-warnings",
            "--time-to-teleport",
            "-1",
            "--tripinfo-output",
            str(trip),
            "--tripinfo-output.write-unfinished",
        ]
    )
    try:
        with (RAW / f"{stem}.csv").open("w", newline="") as file:
            stats = drive(sim, c, key, incident, end, csv.writer(file))
    finally:
        sim.close()
    trips = ET.parse(trip).findall("tripinfo")
    waits = [
        float(x.get("waitingTime"))
        for x in trips
        if float(x.get("depart")) >= cfg.warmup_s
    ]
    assert min(waits) >= 0
    stats.update(
        mean_wait_s=fmean(waits),
        p95_wait_s=float(np.percentile(waits, 95)),
        throughput_veh=sum(float(x.get("arrival")) >= cfg.warmup_s for x in trips),
    )
    if incident.startswith("ev"):
        vehicle = next(x for x in trips if x.get("id") == "ambulance.ev")
        assert float(vehicle.get("arrival")) > 0
        stats.update(
            ambulance_travel_time_s=float(vehicle.get("duration")),
            ambulance_wait_s=float(vehicle.get("waitingTime")),
            ambulance_stops=int(vehicle.get("waitingCount")),
        )
    if incident == "bus":
        stats["corridor_throughput_veh"] = sum(
            float(x.get("arrival")) >= cfg.warmup_s
            and x.get("arrivalLane", "").startswith(("tail_", "out_west_"))
            for x in trips
        )
    return stats


def drive(sim, c, key, incident, end, writer):
    from .incidents import Incident

    event = Incident(incident, c) if incident else None
    roads = layout(sim, c.simulation)
    controllers = {j: CONTROLLERS[key](c) for j in roads}
    for j, ctrl in controllers.items():
        ctrl.watchdog.bind_signals(
            JunctionTopology.from_sumo(c.simulation.network, j), SIGNALS
        )
    corridor = CorridorCoordinatorAgent(c, controllers)
    signals = {j: (Phase.NS_GREEN, 0) for j in roads}
    previous = {}
    regimes = Counter()
    continuous = Counter()
    locks = gates = longest = 0
    writer.writerow(
        [
            "time",
            "junction",
            "active_phase",
            "elapsed",
            "applied_phase",
            "regime",
            "box_lock_active",
            "gate_intervened",
            "blocked_directions",
            "queue_pcu|vehicle_count|mean_wait_s|max_wait_s|arrival_rate",
            "exit_box_occupancy|link_occupancy",
        ]
    )
    for t in range(end):
        stall, ev = event.step(sim, t) if event else (False, False)
        states, blocked = {}, {}
        for j in roads:
            states[j], blocked[j] = observe(
                sim, c, j, t, signals[j], roads[j], previous, stall, ev
            )
        if event and event.ev:
            receipts = event.decide(corridor, states)
        elif key == "S":
            receipts = corridor.step(states)
        else:
            receipts = {j: ctrl.decide(states[j]) for j, ctrl in controllers.items()}
        for j, r in receipts.items():
            p, elapsed = signals[j]
            a = r.applied_phase
            heads = controllers[j].watchdog.mmu.last
            signal = (
                "".join(heads[str(i)] for i in range(len(heads)))
                .replace("Y", "y")
                .replace("R", "r")
            )
            if not elapsed or a != p:
                sim.trafficlight.setRedYellowGreenState(j, signal)
            assert sim.trafficlight.getRedYellowGreenState(j) == signal == SIGNALS[a]
            if event:
                event.audit(t, j, p, elapsed, a)
            signals[j] = (a, elapsed + 1 if a == p else 1)
            lock = a in GREENS and any(blocked[j][d] for d in a.directions)
            s = states[j]
            writer.writerow(
                [
                    t,
                    j,
                    p,
                    elapsed,
                    a,
                    r.regime,
                    int(lock),
                    int(r.gate_intervened),
                    " ".join(d for d, v in blocked[j].items() if v),
                    json.dumps(
                        {
                            d: [
                                x.queue_pcu,
                                x.vehicle_count,
                                x.mean_wait_s,
                                x.max_wait_s,
                                x.arrival_rate,
                            ]
                            for d, x in s.approaches.items()
                        },
                        separators=(",", ":"),
                    ),
                    json.dumps(
                        {
                            d: [x.exit_box_occupancy, x.link_occupancy]
                            for d, x in s.downstream.items()
                        },
                        separators=(",", ":"),
                    ),
                ]
            )
            if t >= c.simulation.warmup_s:
                locks += lock
                gates += r.gate_intervened
                regimes[r.regime] += 1
                for d, v in blocked[j].items():
                    continuous[j, d] = continuous[j, d] + 1 if v else 0
                    longest = max(longest, continuous[j, d])
        sim.simulationStep()
    return {
        **(event.result() if event else {}),
        "box_lock_steps": locks,
        "max_continuous_spillback_s": longest,
        "gate_interventions": gates,
        "regime_distribution": {m: 100 * regimes[m] / regimes.total() for m in Regime},
    }
