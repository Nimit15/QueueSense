"""Deterministic software checks, independent of field certification."""

import json
from xml.etree import ElementTree

from queuesense.agents.corridor_agent import CorridorCoordinatorAgent
from queuesense.agents.vision_agent import VisionAgent
from queuesense.controllers.selector import ContextAwareSelector
from queuesense.core.config import DEFAULT, load_config
from queuesense.core.state import DIRECTIONS, DecisionReceipt, Phase, Regime, advance


def probe(config, j="J1", **west):
    links = config.simulation.receiving_links.get(j, {})
    roi = {
        d: {"link_id": links.get(d, d), "link_occupancy": 0, "exit_box_occupancy": 0}
        for d in DIRECTIONS
    }
    roi["west"].update(west)
    return VisionAgent(config).observe(
        j,
        0,
        Phase.NS_GREEN,
        config.safety.min_green_s,
        {d: {} for d in DIRECTIONS},
        roi,
    )


def flush_trace(config):
    """Keep the receiving link busy until the downstream green is observed."""
    corridor = CorridorCoordinatorAgent(config)
    frames = {j: probe(config, j) for j in corridor.controllers}
    up = frames["J1"]
    up.approaches["west"] = up.approaches["west"].model_copy(
        update={"ambulance_present": True}
    )
    up.downstream["west"] = up.downstream["west"].model_copy(
        update={"link_occupancy": 1}
    )
    dt = config.simulation.step_length_s
    trace = []
    while frames["J1"].sim_time_s < config.controllers.emergency.max_preemption_s:
        receipts = corridor.step(frames)
        trace.append(receipts)
        if receipts["J1"].applied_phase == Phase.EW_GREEN:
            break
        frames = {
            j: advance(state, receipts[j].applied_phase, dt)
            for j, state in frames.items()
        }
        if receipts["J2"].applied_phase == Phase.EW_GREEN:
            frames["J1"].downstream["west"] = probe(config).downstream["west"]
    return trace


class PassportAuditor:
    def __init__(self, config, topology=None):
        self.config = config
        self.links = config.simulation.receiving_links if topology is None else topology

    def missing_network_links(self):
        root = ElementTree.parse(DEFAULT.parents[1] / self.config.simulation.network)
        edges = {
            e.get("id"): e for e in root.findall("edge") if len(e.findall("lane")) == 2
        }

        coords = {
            n.get("id"): (float(n.get("x")), float(n.get("y")))
            for n in root.findall("junction")
        }

        def physical(j, direction, link):
            if link not in edges or edges[link].get("from") != j:
                return False
            x, y = coords[j]
            u, v = coords[edges[link].get("to")]
            # The receiving edge points away from the named approach.
            if not {"west": u > x, "east": u < x, "north": v < y, "south": v > y}[
                direction
            ]:
                return False
            return {
                c.get("fromLane")
                for c in root.findall("connection")
                if c.get("tl") == j
                and c.get("dir") == "s"
                and c.get("to") == link
                and c.get("from") in edges
                and edges[c.get("from")].get("to") == j
            } == {"0", "1"}

        return [
            f"{j}/{d}"
            for j in self.config.simulation.receiving_links
            for d in DIRECTIONS
            if not physical(j, d, self.links.get(j, {}).get(d))
        ]

    def emergency_safe(self):
        trace = flush_trace(self.config)
        s = self.config.safety
        dt = self.config.simulation.step_length_s
        if not any(
            m.msg_type == "EMERGENCY_FLUSH_REQ"
            and m.from_junction == "J1"
            and m.to_junction == "J2"
            for m in trace[0]["J2"].peer_messages
        ):
            return False
        starts = {}
        for j in ("J1", "J2"):
            phases = [row[j].applied_phase for row in trace]
            if Phase.EW_GREEN not in phases:
                return False
            starts[j] = phases.index(Phase.EW_GREEN)
            seq = phases[: starts[j]]
            ny = seq.count(Phase.NS_YELLOW)
            nr = seq.count(Phase.NS_ALL_RED)
            ng = seq.count(Phase.NS_GREEN)
            if (
                ny * dt < s.yellow_s
                or nr * dt < s.all_red_s
                or seq
                != [Phase.NS_GREEN] * ng
                + [Phase.NS_YELLOW] * ny
                + [Phase.NS_ALL_RED] * nr
            ):
                return False
        return starts["J2"] < starts["J1"]

    def run(self):
        c = self.config
        s = c.safety
        links = c.simulation.receiving_links
        complete = (
            {"J1", "J2"} <= links.keys()
            and self.links.keys() == links.keys()
            and all(
                set(mapping) == set(DIRECTIONS)
                and len(set(mapping.values())) == len(DIRECTIONS)
                and all(
                    isinstance(link, str) and link.strip() and link == links[j][d]
                    for d, link in mapping.items()
                )
                for j, mapping in self.links.items()
            )
        )
        timings = (
            10 <= s.min_green_s < s.max_green_s <= 60
            and s.yellow_s >= 5
            and s.all_red_s >= 2
            and s.pedestrian_walk_s >= 7
            and s.pedestrian_clearance_s >= 5
            and s.pedestrian_walk_s + s.pedestrian_clearance_s <= s.max_green_s
        )
        good = probe(c)
        bad = probe(c, age_s=s.stale_telemetry_s + c.simulation.step_length_s)
        corrupt = probe(c, link_occupancy=-1)
        controller = ContextAwareSelector(c)
        samples = [bad] * 3 + [good] * 3
        flags = [
            controller.decide(
                frame.model_copy(update={"sim_time_s": i * c.simulation.step_length_s})
            ).watchdog_fallback
            for i, frame in enumerate(samples)
        ]
        unknown = all(
            ContextAwareSelector(c).decide(frame).regime == Regime.UNKNOWN
            for frame in (bad, corrupt)
        )
        instances = CorridorCoordinatorAgent(c).controllers
        first, second = [ContextAwareSelector(c).decide(good) for _ in range(2)]
        schema = (
            first == second
            and DecisionReceipt.model_validate_json(first.model_dump_json()) == first
            and first.model_fields_set == DecisionReceipt.model_fields.keys()
            and bool(first.human_explanation)
        )
        return {
            "topology": complete and not self.missing_network_links(),
            "safety_timing": timings,
            "hysteresis": c.controllers.selector_v2.ordered(),
            "watchdog": flags == [False, False, True, True, True, False],
            "unknown": unknown,
            "isolation": len({id(x) for x in instances.values()})
            == len(instances)
            >= 2,
            "emergency_flush": self.emergency_safe()
            if {"J1", "J2"} <= links.keys()
            else False,
            "receipt": schema,
        }


if __name__ == "__main__":
    config = load_config()
    auditor = PassportAuditor(config)
    checks = auditor.run()
    print(
        json.dumps(
            {
                "scope": "physical SUMO network",
                "receiving_links": auditor.links,
                "missing_SUMO_links": auditor.missing_network_links(),
                "thresholds": {
                    k: v
                    for k, v in config.controllers.selector_v2.model_dump().items()
                    if k.endswith("_threshold")
                },
                "checks": checks,
            },
            indent=2,
        )
    )
    raise SystemExit(int(not all(checks.values())))
