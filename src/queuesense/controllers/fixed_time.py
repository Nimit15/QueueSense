from queuesense.agents.safety_watchdog import fixed_target

from .base import BaseController, Regime


class FixedTimeController(BaseController):
    controller_id = "A"

    def propose(self, state, messages=()):
        g = fixed_target(state, self.c.fixed_time)
        return g, g, Regime.CLEAR
