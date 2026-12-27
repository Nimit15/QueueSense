from dataclasses import dataclass

from queuesense.core.state import PeerMessage, Phase


@dataclass(frozen=True)
class Request:
    target: Phase
    emergency: bool = False
    stage: Phase | None = None
    hold_red: bool = False
    manual: bool = False


class EmergencyFlushAgent:
    """One incident per directed corridor leg. Require departure before rearming."""

    def __init__(self, config):
        self.plan = config.controllers.emergency
        self.s = config.safety
        self.nominal = config.controllers.fixed_time
        self.tracked = False
        self.recovery_green = {}
        self.start = None
        self.recovery_until = None
        self.released = False
        self.expired = False
        self.lead_s = 0
        self.last_seen = None
        self.last_arm = None
        self.eta = float("inf")

    def step(self, up, down, d):
        p = self.plan
        t = up.sim_time_s
        a = up.approaches[d]
        if a.ambulance_present:
            self.last_seen, self.last_arm = t, a
        elif self.last_seen is not None and t - self.last_seen <= 1.5:
            a = self.last_arm
        self.eta = (
            max(0, a.ambulance_eta_s - (t - self.last_seen))
            if a.ambulance_present and a.ambulance_eta_s is not None
            else float("inf")
        )
        g = Phase.NS_GREEN if d in Phase.NS_GREEN.directions else Phase.EW_GREEN
        u, v = up.junction_id, down.junction_id
        if not a.ambulance_present:
            self.expired = False
        if self.start is not None and (
            not a.ambulance_present
            or (not a.ambulance_tracked and t - self.start >= p.max_preemption_s)
        ):
            self.start = None
            self.expired = a.ambulance_present
            self.recovery_until = t + p.post_recovery_boost_s
            if self.tracked:
                # Repay cross-street delay over one green, then release to pressure.
                nominal = (
                    self.nominal.ns_green_s
                    if g == Phase.EW_GREEN
                    else self.nominal.ew_green_s
                )
                for state in (up, down):
                    wait = max(
                        state.approaches[x].max_wait_s for x in g.opposite.directions
                    )
                    adjustment = max(
                        -0.17, min(0.20, (wait - nominal) / self.nominal.cycle_s)
                    )
                    self.recovery_green[state.junction_id] = min(
                        self.s.max_green_s,
                        max(self.s.min_green_s, nominal * (1 + adjustment)),
                    )
                self.recovery_until = (
                    t
                    + self.s.yellow_s
                    + self.s.all_red_s
                    + max(self.recovery_green.values())
                )
        if not a.ambulance_present or self.expired:
            if self.recovery_until is not None and t < self.recovery_until:
                if not self.tracked:
                    return {j: Request(g.opposite) for j in (u, v)}, []
                commands = {}
                for state in (up, down):
                    j = state.junction_id
                    if j not in self.recovery_green:
                        continue
                    if (
                        state.active_phase == g.opposite
                        and state.phase_elapsed_s >= self.recovery_green[j]
                    ):
                        del self.recovery_green[j]
                    elif state.valid(self.s):
                        commands[j] = Request(g.opposite)
                return commands, []
            return {}, []
        if self.start is None:
            self.start = t
            self.tracked = a.ambulance_tracked
            self.recovery_green.clear()
            self.released = False
            # Allow the excess downstream queue to discharge while J1 clears.
            # Estimate simultaneous discharge from both approaches.
            queue = down.approaches[d].queue_pcu
            upstream = a.queue_pcu
            excess_s = (queue - upstream) / p.discharge_pcu_per_s
            self.lead_s = max(
                1.0,
                min(p.flush_lead_time_s, excess_s - self.s.yellow_s - self.s.all_red_s),
            )
        obs = up.downstream[d]
        clear = (
            obs.is_valid(self.s.stale_telemetry_s)
            and max(obs.link_occupancy, obs.exit_box_occupancy)
            < p.min_clear_exit_occupancy
        )
        due = self.eta <= p.flush_lead_time_s
        messages = []

        def send(src, dst, kind):
            messages.append(
                PeerMessage(
                    from_junction=src,
                    to_junction=dst,
                    msg_type=kind,
                    movement=d,
                    severity=1,
                    timestamp_s=t,
                )
            )

        if not self.released:
            if not clear or a.ambulance_tracked:
                send(u, v, "EMERGENCY_FLUSH_REQ")
            ready = clear or due
            if a.ambulance_tracked:
                ready = (
                    down.active_phase == g
                    and down.phase_elapsed_s >= self.lead_s
                    and clear
                )
            if ready:
                self.released = True
                if clear or a.ambulance_tracked:
                    send(v, u, "FLUSH_READY")
        if self.released:
            send(u, v, "GREEN_WAVE_HINT")
        return {
            u: Request(g, True) if self.released else Request(g.opposite, True, g),
            v: Request(g, True),
        }, messages
