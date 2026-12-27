from .base import BaseController, Regime


class ActuatedController(BaseController):
    controller_id = "B"
    last_call = None
    last_green = None

    def propose(self, state, messages=()):
        g = state.active_phase.green
        c = self.c.actuated
        if self.last_green != g:
            self.last_green = g
            self.last_call = state.sim_time_s - state.phase_elapsed_s
        if any(
            state.approaches[d].vehicle_count or state.approaches[d].arrival_rate
            for d in g.directions
        ):
            self.last_call = state.sim_time_s
        if state.phase_elapsed_s >= c.max_green_s or (
            state.phase_elapsed_s >= c.min_green_s
            and state.sim_time_s - self.last_call >= c.gap_threshold_s
        ):
            g = g.opposite
        return g, g, Regime.CLEAR
