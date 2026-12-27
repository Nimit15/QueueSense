"""Physical injection and independent audit of applied phases."""

from statistics import fmean

from queuesense.agents.emergency_agent import Request
from queuesense.core.state import GREENS, Phase


class Incident:
    def __init__(self, name, config):
        self.name = name
        self.ev = name.startswith("ev")
        self.config = config
        self.violations = self.stopped = self.requests = self.boost = 0
        self.cleared = None
        self.recovered = {}
        self.greens = {}
        self.interruptions = 0
        self.entered = None
        self.start = config.simulation.warmup_s + 70
        self.active = False
        self.local = False

    def step(self, sim, t):
        if t == self.start:
            if self.ev:
                sim.vehicle.add(
                    "ambulance.ev",
                    "west",
                    "ambulance",
                    departLane="best",
                    departSpeed="max",
                )
            else:
                sim.vehicle.add("bus.stall", "west", "bus", departLane="best")
                sim.vehicle.setStop(
                    "bus.stall", "art_east_1", pos=90, laneIndex=0, duration=180
                )
        stall = False
        if t > self.start:
            ids = sim.vehicle.getIDList()
            if self.ev:
                self.active = self.local = False
            if self.ev and "ambulance.ev" in ids:
                if self.entered is None:
                    self.entered = t
                road = sim.vehicle.getRoadID("ambulance.ev")
                if road == "art_east_out" and self.cleared is None:
                    self.cleared = t
                self.active = self.cleared is None
                self.local = road == "in_west"
            elif not self.ev and "bus.stall" in ids:
                stall = sim.vehicle.isStopped("bus.stall")
                self.stopped += stall
        return stall, self.active

    def decide(self, corridor, states):
        if self.name == "ev_flush":
            receipts = corridor.step(states)
            self.requests += sum(
                m.msg_type == "EMERGENCY_FLUSH_REQ"
                for m in receipts["J2"].peer_messages
            )
            self.boost += int(
                corridor.legs["J1", "J2", "west"].recovery_until is not None
                and states["J1"].sim_time_s
                < corridor.legs["J1", "J2", "west"].recovery_until
            )
            return receipts
        local = self.name == "ev_local" and self.local
        return {
            j: ctrl.decide(
                states[j],
                request=Request(Phase.EW_GREEN, True) if local and j == "J1" else None,
            )
            for j, ctrl in corridor.controllers.items()
        }

    def audit(self, t, j, p, elapsed, a):
        if p != a:
            s = self.config.safety
            stages = list(Phase)
            minimum = (
                s.min_green_s
                if p in GREENS
                else s.yellow_s
                if p.name.endswith("YELLOW")
                else s.all_red_s
            )
            self.violations += int(
                a != stages[(stages.index(p) + 1) % len(stages)]
                or elapsed < minimum
                or (p in GREENS and elapsed > s.max_green_s)
            )
        if self.active and p == Phase.EW_GREEN and a != p and j in self.greens:
            self.interruptions += 1
        if self.active and a == Phase.EW_GREEN:
            self.greens.setdefault(j, t)
        if self.cleared and a == Phase.NS_GREEN:
            self.recovered.setdefault(j, t - self.cleared)

    def result(self):
        if not self.ev:
            assert self.stopped == 180, self.stopped
            return {"stopped_s": self.stopped}
        assert len(self.recovered) == 2 and not self.violations
        if self.name == "ev_flush":
            assert (
                self.requests and self.greens["J2"] < self.greens["J1"] and self.boost
            )
        return {
            "safety_violations": self.violations,
            "entry_to_J2_exit_s": self.cleared - self.entered,
            "green_interruptions": self.interruptions,
            "cross_street_recovery_delay_s": max(self.recovered.values()),
            "flush_request_s": self.requests,
            "recovery_boost_s": self.boost,
            "J2_green_lead_s": self.greens["J1"] - self.greens["J2"],
        }


def experiment(name, modes, scenario, metrics):
    from concurrent.futures import ProcessPoolExecutor

    from queuesense.core.config import load_config

    from .sumo_runner import run, save

    seeds = load_config().simulation.seeds[:5]
    with ProcessPoolExecutor(5) as pool:
        jobs = {
            mode: [pool.submit(run, scenario, n, key, incident, 1200) for n in seeds]
            for mode, (key, incident) in modes.items()
        }
        table = {}
        samples = {}
        for mode, group in jobs.items():
            rows = [job.result() for job in group]
            samples[mode] = [{k: r[k] for k in metrics} for r in rows]
            table[mode] = {metric: fmean(r[metric] for r in rows) for metric in metrics}
            print(mode, table[mode])
    save(
        name,
        {
            "seeds": seeds,
            "scenario": scenario,
            "duration_s": 1200,
            "rows": table,
            "samples": samples,
        },
    )
