import pytest

from queuesense.controllers.queue_pressure import QueuePressureController
from queuesense.controllers.queuesense_ablation import (
    BinaryGateController,
    GateOffController,
)
from queuesense.controllers.selector import ContextAwareSelector
from queuesense.core.state import Phase, Regime
from queuesense.shadow.passport import probe


def demand(config, **obs):
    f = probe(config, **obs)
    for d, q in [("west", 30), ("north", 20)]:
        f.approaches[d] = f.approaches[d].model_copy(update={"queue_pcu": q})
    return f


def test_parity(config):
    f = demand(config)
    r = ContextAwareSelector(config).decide(f)
    assert r.regime == Regime.CLEAR
    assert (
        r.applied_phase
        == QueuePressureController(config).decide(f).applied_phase
        == Phase.NS_YELLOW
    )
    f.approaches["west"] = f.approaches["west"].model_copy(update={"queue_pcu": 21})
    assert ContextAwareSelector(config).decide(f).gated_phase == Phase.NS_GREEN


@pytest.mark.parametrize("zone", ["exit_box_occupancy", "link_occupancy"])
def test_schmitt(config, zone):
    s = ContextAwareSelector(config)

    def step(x):
        return s.decide(demand(config, **{zone: x}))

    assert step(0.5).regime == Regime.ELEVATED_RISK
    assert step(0.85).gate_intervened
    assert step(0.1).regime == Regime.BLOCKED
    assert step(0.42).regime == Regime.BLOCKED
    assert step(0.3).regime == Regime.CLEAR
    assert step(0.42).regime == Regime.CLEAR


def test_discount_and_unknown(config):
    s = ContextAwareSelector(config)
    for obs in [{"stalled_lane_fraction": 1}, {"link_occupancy": 0.53}]:
        r = s.decide(demand(config, **obs))
        assert r.regime == Regime.ELEVATED_RISK and r.gate_intervened
    for obs in [{"age_s": 4}, {"confidence": 0}, {"sensor_ok": False}]:
        r = s.decide(demand(config, **obs))
        assert r.regime == Regime.UNKNOWN
    assert r.watchdog_fallback


def test_ablation(config):
    f = demand(config, link_occupancy=0.99)
    assert BinaryGateController(config).decide(f).gated_phase == Phase.EW_GREEN
    f = demand(config, exit_box_occupancy=0.99)
    assert GateOffController(config).decide(f).gated_phase == Phase.EW_GREEN
    b = BinaryGateController(config)
    assert b.decide(f).gated_phase == Phase.NS_GREEN
    assert (
        b.decide(demand(config, exit_box_occupancy=0.59)).gated_phase == Phase.EW_GREEN
    )
    f.downstream["north"] = f.downstream["west"]
    f.approaches["north"] = f.approaches["north"].model_copy(update={"max_wait_s": 40})
    assert ContextAwareSelector(config).decide(f).gated_phase == Phase.NS_GREEN
