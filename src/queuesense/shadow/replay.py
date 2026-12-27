"""One-step counterfactuals conditioned on observed phases, never fed back."""

import csv
import json
from concurrent.futures import ProcessPoolExecutor
from statistics import fmean

from queuesense.agents.corridor_agent import CorridorCoordinatorAgent
from queuesense.core.config import load_config
from queuesense.core.state import (
    GREENS,
    ApproachState,
    DownstreamObservation,
    Phase,
    TrafficState,
)
from queuesense.simulation.sumo_runner import RAW, SCENARIOS, save


def decode(row, c):
    t, j, phase, elapsed, applied, _, lock, _, blocked, queues, occupancies = row
    approaches = {
        d: ApproachState(
            approach=d,
            queue_pcu=q,
            vehicle_count=count,
            mean_wait_s=mean,
            max_wait_s=maximum,
            arrival_rate=arrivals,
        )
        for d, (q, count, mean, maximum, arrivals) in json.loads(queues).items()
    }
    downstream = {
        d: DownstreamObservation(
            link_id=c.simulation.receiving_links[j][d],
            exit_box_occupancy=box,
            link_occupancy=link,
        )
        for d, (box, link) in json.loads(occupancies).items()
    }
    state = TrafficState(
        junction_id=j,
        sim_time_s=int(t),
        active_phase=Phase(phase),
        phase_elapsed_s=int(elapsed),
        approaches=approaches,
        downstream=downstream,
    )
    actual = Phase(applied)
    blocked = set(blocked.split())
    wasted = actual in GREENS and bool(blocked.intersection(actual.directions))
    assert wasted == bool(int(lock))
    return state, wasted, blocked


def replay(args):
    scenario, seed, baseline = args
    c = load_config()
    selector = CorridorCoordinatorAgent(c)
    gates = wasted = avoided = count = 0
    with (RAW / f"{scenario}_{seed}_{baseline}.csv").open(newline="") as file:
        reader = csv.reader(file)
        next(reader)
        for t in range(c.simulation.duration_s):
            pair = {j: decode(next(reader), c) for j in selector.controllers}
            assert all(
                state.junction_id == j and state.sim_time_s == t
                for j, (state, _, _) in pair.items()
            )
            receipts = selector.step({j: v[0] for j, v in pair.items()})
            if t < c.simulation.warmup_s:
                continue
            for j, r in receipts.items():
                _, lost, blocked = pair[j]
                count += 1
                gates += r.gate_intervened
                wasted += lost
                avoided += lost and (
                    r.applied_phase not in GREENS
                    or not blocked.intersection(r.applied_phase.directions)
                )
        assert next(reader, None) is None
    return {
        "gate_interventions_shadow": gates,
        "wasted_green_on_blocked_exit_seconds": wasted,
        "one_step_avoided_seconds": avoided,
        "shadow_decision_receipts_count": count,
    }


if __name__ == "__main__":
    seeds = load_config().simulation.seeds
    table = {}
    with ProcessPoolExecutor(6) as pool:
        for s in SCENARIOS:
            table[s] = {}
            for baseline in ("A", "C"):
                rows = list(pool.map(replay, [(s, n, baseline) for n in seeds]))
                summary = {k: fmean(r[k] for r in rows) for k in rows[0]}
                if s in ("bottleneck", "surge"):
                    assert (
                        summary["wasted_green_on_blocked_exit_seconds"] > 0
                        and summary["one_step_avoided_seconds"] > 0
                    )
                table[s][baseline] = summary
    save(
        "shadow_replay_summary",
        {
            "seeds": seeds,
            "method": "Junction-seconds on observed baseline states after warmup. Avoided counts only shadow applied phases no longer serving a halted movement, not realized time savings.",
            "scenarios": table,
        },
    )
