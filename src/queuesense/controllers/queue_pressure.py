from .base import BaseController, Regime, choose, pressure


class QueuePressureController(BaseController):
    controller_id = "C"

    def propose(self, state, messages=()):
        g = choose(pressure(state, self.c.queue_pressure), state.active_phase.green)
        return g, g, Regime.CLEAR
