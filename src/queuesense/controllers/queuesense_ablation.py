from .base import GREENS, Regime
from .queue_pressure import QueuePressureController


class GateOffController(QueuePressureController):
    controller_id = "D1"


class BinaryGateController(QueuePressureController):
    controller_id = "D2"

    def propose(self, state, messages=()):
        raw, _, _ = super().propose(state)
        if not state.valid(self.config.safety):
            return raw, state.active_phase.green, Regime.UNKNOWN
        blocked = [
            g
            for g in GREENS
            if any(
                state.downstream[d].exit_box_occupancy
                >= self.c.selector_v2.exit_box_block_threshold
                for d in g.directions
            )
        ]
        return (
            raw,
            raw.opposite if blocked == [raw] else raw,
            Regime.BLOCKED if blocked else Regime.CLEAR,
        )
