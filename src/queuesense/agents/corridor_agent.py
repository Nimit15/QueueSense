import itertools
from enum import StrEnum

from queuesense.core.state import PeerMessage, Phase

from .emergency_agent import EmergencyFlushAgent, Request


class PoliceOverride(StrEnum):
    FORCE_PHASE = "FORCE_PHASE"
    ALL_RED_HOLD = "ALL_RED_HOLD"
    CORRIDOR_PRIORITY = "CORRIDOR_PRIORITY"
    RELEASE_TO_AUTO = "RELEASE_TO_AUTO"


class CorridorCoordinatorAgent:
    def __init__(self, config, controllers=None, axis=Phase.EW_GREEN):
        if controllers is None:
            from queuesense.controllers.selector import ContextAwareSelector

            controllers = {
                j: ContextAwareSelector(config)
                for j in config.simulation.receiving_links
            }
        self.controllers = dict(controllers)
        for instances in (
            controllers.values(),
            [c.watchdog for c in controllers.values()],
        ):
            if len(set(map(id, instances))) != len(controllers):
                raise ValueError("Shared junction instance")
        self.config = config
        self.axis = axis
        reverse, forward = (
            ("east", "west") if axis == Phase.EW_GREEN else ("south", "north")
        )
        ids = list(controllers)
        self.legs = {
            (u, v, d): EmergencyFlushAgent(config)
            for a, b in itertools.pairwise(ids)
            for u, v, d in [(a, b, forward), (b, a, reverse)]
        }
        self.offsets = {}
        self.arrivals = {}
        self.manual = {}
        self.discharge = {}
        self.flow = {}
        self.priority_leg = None

    def observe_flow(self, key, dt, vehicles, metres):
        """Smooth vehicles/s and occupied metres/s on the same four-second horizon."""
        alpha = 1 - 0.5 ** (dt / 2)
        for rates, count in ((self.discharge, vehicles), (self.flow, metres)):
            sample = count / dt
            rates[key] = rates.get(key, sample) * (1 - alpha) + sample * alpha
        return self.flow[key]

    def travel_time(self, leg, seconds):
        # A queued platoon also needs one observed discharge headway to launch.
        u, _, d = leg
        rate = self.discharge.get((u, d))
        return seconds if rate is None else seconds + min(5, 1 / max(rate, 0.2))

    def override(self, action, t, junction_id=None, phase=None):
        action = PoliceOverride(action)
        if action == PoliceOverride.FORCE_PHASE and phase not in (
            Phase.NS_GREEN,
            Phase.EW_GREEN,
        ):
            raise ValueError("FORCE_PHASE requires a vehicle green")
        if action == PoliceOverride.CORRIDOR_PRIORITY:
            phase = self.axis
            junction_id = None
        targets = [junction_id] if junction_id is not None else self.controllers
        for j in targets:
            watchdog = self.controllers[j].watchdog
            if (
                watchdog.alert(
                    timestamp_s=t,
                    junction_id=j,
                    severity="INFO",
                    fault_code="POLICE_OVERRIDE",
                    root_cause=f"{action} {phase or ''}".strip(),
                    auto_fix_action="Route through interlock",
                    current_safety_mode="AUTO"
                    if action == PoliceOverride.RELEASE_TO_AUTO
                    else str(action),
                )
                is None
            ):
                raise RuntimeError("Cannot audit override")
            if action == PoliceOverride.RELEASE_TO_AUTO:
                self.manual.pop(j, None)
            else:
                self.manual[j] = Request(
                    Phase(phase or self.axis),
                    hold_red=action == PoliceOverride.ALL_RED_HOLD,
                    manual=True,
                )

    def step(self, states):
        if (
            states.keys() != self.controllers.keys()
            or any(j != s.junction_id for j, s in states.items())
            or len({s.sim_time_s for s in states.values()}) != 1
        ):
            raise ValueError("Expected synchronous junction frames")
        messages = []
        requests = {}
        priority = []
        frames = dict(states)
        safety = self.config.safety
        for controller in self.controllers.values():
            controller.watchdog.peer_assisted = False
        # Only substitute a second observation of the SAME physical link.
        # A neighbour's unrelated exits cannot certify a missing crossing.
        for u, v, d in self.legs:
            local = states[u].downstream[d]
            peer = states[v].upstream_link
            watch = self.controllers[u].watchdog
            if local.is_valid(safety.stale_telemetry_s) or peer is None:
                continue
            if (
                peer.link_id == local.link_id
                and peer.is_valid(safety.stale_telemetry_s)
                and states[v].valid(safety)
                and not self.controllers[v].watchdog.isolated
                and not watch.isolated
            ):
                frames[u] = frames[u].model_copy(
                    update={"downstream": {**frames[u].downstream, d: peer}}
                )
                watch.peer_assisted = frames[u].valid(safety)
            else:
                watch.fallback = True
                watch.good = 0
        states = dict(frames)
        for leg, agent in self.legs.items():
            u, v, d = leg
            up, down = states[u], states[v]
            t = up.sim_time_s
            obs = down.downstream[d]
            c = self.config.controllers.selector_v2
            warn, stalled = True, True
            if obs.is_valid(self.config.safety.stale_telemetry_s):
                warn = (
                    obs.link_occupancy >= c.link_block_threshold
                    or max(obs.exit_box_occupancy, obs.projected_exit(c.lookahead_s))
                    >= c.exit_box_block_threshold
                )
                stalled = obs.stalled_lane_fraction or float(
                    down.approaches[d].stalled_vehicle
                )
                local = frames[u].downstream[d]
                changes = {}
                if warn:
                    severity = max(
                        obs.link_occupancy,
                        obs.exit_box_occupancy,
                        obs.projected_exit(c.lookahead_s),
                    )
                    messages.append(
                        PeerMessage(
                            from_junction=v,
                            to_junction=u,
                            msg_type="SPILLBACK_WARN",
                            movement=d,
                            severity=severity,
                            timestamp_s=t,
                        )
                    )
                    if local.link_occupancy is not None:
                        changes["link_occupancy"] = max(
                            local.link_occupancy, c.link_block_threshold
                        )
                if stalled:
                    messages.append(
                        PeerMessage(
                            from_junction=v,
                            to_junction=u,
                            msg_type="STALLED_LANE_ALERT",
                            movement=d,
                            severity=stalled,
                            timestamp_s=t,
                        )
                    )
                    changes["stalled_lane_fraction"] = max(
                        stalled, local.stalled_lane_fraction
                    )
                if changes:
                    frames[u] = frames[u].model_copy(
                        update={
                            "downstream": {
                                **frames[u].downstream,
                                d: local.model_copy(update=changes),
                            }
                        }
                    )
            if (
                up.active_phase == self.axis
                and up.phase_elapsed_s <= self.config.simulation.step_length_s
                and up.approaches[d].vehicle_count
            ):
                self.offsets.setdefault(
                    leg, t + self.travel_time(leg, self.config.simulation.wave_offset_s)
                )
            if leg in self.offsets and t >= self.offsets[leg]:
                del self.offsets[leg]
                messages.append(
                    PeerMessage(
                        from_junction=u,
                        to_junction=v,
                        msg_type="GREEN_WAVE_HINT",
                        movement=d,
                        severity=1,
                        timestamp_s=t,
                    )
                )
            arm = up.approaches[d]
            if (
                arm.platoon_speed
                and arm.corridor_length
                and up.active_phase == self.axis
                and not arm.ambulance_present
                and leg not in self.arrivals
            ):
                self.arrivals[leg] = t + self.travel_time(
                    leg, arm.corridor_length / arm.platoon_speed
                )
                self.offsets.pop(leg, None)
            if leg in self.arrivals:
                eta = self.arrivals[leg] - t
                if eta < -2:
                    del self.arrivals[leg]
                elif (
                    up.valid(self.config.safety)
                    and down.valid(self.config.safety)
                    and not warn
                    and not stalled
                ):
                    messages.append(
                        PeerMessage(
                            from_junction=u,
                            to_junction=v,
                            msg_type="GREEN_WAVE_HINT",
                            movement=d,
                            severity=1,
                            timestamp_s=t,
                            eta_s=max(0, eta),
                        )
                    )
            commands, events = agent.step(up, down, d)
            if any(r.emergency for r in commands.values()):
                priority.append((agent.eta, leg, commands, events))
            else:
                requests.update(commands)
        self.priority_leg = None
        if priority:
            _, self.priority_leg, commands, events = min(priority)
            requests.update(commands)
            messages.extend(events)
        return {
            j: controller.decide(
                frames[j],
                request=self.manual.get(j, requests.get(j)),
                messages=tuple(
                    m for m in messages if j in (m.from_junction, m.to_junction)
                ),
            )
            for j, controller in self.controllers.items()
        }
