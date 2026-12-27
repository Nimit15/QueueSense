from queuesense.core.state import DIRECTIONS

from .base import GREENS, BaseController, Regime, choose, pressure


class ContextAwareSelector(BaseController):
    controller_id = "S"

    def __init__(self, config):
        super().__init__(config)
        self.modes = {}

    def capacity(self, d, obs, stalled):
        c = self.c.selector_v2
        box = max(obs.exit_box_occupancy, obs.projected_exit(c.lookahead_s))
        link = obs.link_occupancy
        lane = obs.stalled_lane_fraction or float(stalled)
        old, age = self.modes.get(d, (Regime.CLEAR, 0))
        clear = box <= c.exit_box_clear_threshold and link <= c.link_clear_threshold
        if box >= c.exit_box_block_threshold or link >= c.link_block_threshold:
            mode = Regime.BLOCKED
        elif old == Regime.BLOCKED and not clear:
            mode = old
        elif (
            lane
            or box >= c.exit_box_soft_threshold
            or link >= c.link_soft_threshold
            or (old == Regime.ELEVATED_RISK and not clear)
        ):
            mode = Regime.ELEVATED_RISK
        else:
            mode = Regime.CLEAR
        # Escalate immediately, hold before relaxing a restriction.
        if age < c.min_mode_persistence_steps and (
            old == Regime.BLOCKED or mode == Regime.CLEAR
        ):
            mode = old
        self.modes[d] = (mode, age + 1 if old == mode else 1)
        if mode == Regime.BLOCKED:
            return 0
        if mode == Regime.CLEAR:
            return 1
        saturation = max(
            0,
            (box - c.exit_box_clear_threshold)
            / (c.exit_box_block_threshold - c.exit_box_clear_threshold),
            (link - c.link_clear_threshold)
            / (c.link_block_threshold - c.link_clear_threshold),
        )
        return (1 - c.soft_discount_max * saturation) * (
            1 - c.stalled_lane_capacity_penalty * lane
        )

    def propose(self, state, messages=()):
        scores = pressure(state, self.c.queue_pressure)
        g = state.active_phase.green
        raw = choose(scores, g)
        if not state.valid(self.config.safety):
            return raw, g, Regime.UNKNOWN
        capacity = {
            d: self.capacity(
                d, state.downstream[d], state.approaches[d].stalled_vehicle
            )
            for d in DIRECTIONS
        }
        blocked = [
            p
            for p in GREENS
            if any(self.modes[d][0] == Regime.BLOCKED for d in p.directions)
        ]
        if blocked:
            if len(blocked) == 1:
                return raw, blocked[0].opposite, Regime.BLOCKED
            waits = {
                p: max(state.approaches[d].max_wait_s for d in p.directions)
                for p in GREENS
            }
            return raw, choose(waits, raw), Regime.BLOCKED
        adjusted = {
            p: scores[p] * min(capacity[d] for d in p.directions) for p in GREENS
        }
        mode = (
            Regime.ELEVATED_RISK
            if any(m == Regime.ELEVATED_RISK for m, _ in self.modes.values())
            else Regime.CLEAR
        )
        if mode == Regime.CLEAR:
            for message in messages:
                if (
                    message.msg_type == "GREEN_WAVE_HINT"
                    and message.to_junction == state.junction_id
                    and message.timestamp_s == state.sim_time_s
                ):
                    preferred = g if message.movement in g.directions else g.opposite
                    if message.eta_s is None:
                        if scores[g] == scores[g.opposite]:
                            return preferred, preferred, mode
                    elif (
                        message.eta_s
                        <= self.config.safety.yellow_s
                        + self.config.safety.all_red_s
                        + 1
                    ):
                        adjusted[preferred] += (
                            2 * self.c.selector_v2.switch_hysteresis_margin
                        )
                        break
        return (
            raw,
            choose(adjusted, g, self.c.selector_v2.switch_hysteresis_margin),
            mode,
        )
