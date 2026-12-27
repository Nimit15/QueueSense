from queuesense.agents.safety_watchdog import SafetyWatchdogAgent
from queuesense.controllers.actuated import ActuatedController
from queuesense.controllers.fixed_time import FixedTimeController
from queuesense.core.state import Phase, advance
from queuesense.shadow.passport import probe


def test_full_cycle(config):
    frame = probe(config).model_copy(update={"phase_elapsed_s": 0})
    controller = FixedTimeController(config)
    phases = []
    for _ in range(90):
        r = controller.decide(frame)
        phases.append(r.applied_phase)
        frame = advance(frame, r.applied_phase, 1)
    assert (
        phases
        == [Phase.NS_GREEN] * 38
        + [Phase.NS_YELLOW] * 5
        + [Phase.NS_ALL_RED] * 2
        + [Phase.EW_GREEN] * 38
        + [Phase.EW_YELLOW] * 5
        + [Phase.EW_ALL_RED] * 2
    )


def test_protection(config):
    w = SafetyWatchdogAgent(config)
    f = probe(config)

    def apply(t, target=Phase.EW_GREEN):
        return w.apply(f.model_copy(update={"phase_elapsed_s": t}), target)[0]

    assert apply(9) == Phase.NS_GREEN
    f.approaches["north"] = f.approaches["north"].model_copy(
        update={"pedestrian_waiting": True}
    )
    assert apply(10) == Phase.NS_GREEN
    f.approaches["north"] = probe(config).approaches["north"]
    assert apply(11) == Phase.NS_GREEN
    assert apply(12) == Phase.NS_YELLOW
    assert apply(60, Phase.NS_GREEN) == Phase.NS_YELLOW
    f.approaches["east"] = f.approaches["east"].model_copy(update={"max_wait_s": 90})
    assert apply(15, Phase.NS_GREEN) == Phase.NS_YELLOW


def test_fallback(config):
    w = SafetyWatchdogAgent(config)
    good = probe(config)
    bad = probe(config, sensor_ok=False)
    results = [
        w.apply(f, Phase.EW_GREEN)
        for f in [bad, bad, good, bad, bad, bad, good, good, bad, good, good, good]
    ]
    assert [r[2].fallback_active for r in results] == [False] * 5 + [True] * 6 + [False]
    assert results[5][0] == Phase.NS_GREEN
    assert results[-1][2].heartbeat == 12


def test_gap(config):
    b = ActuatedController(config)
    f = probe(config)
    f.approaches["north"] = f.approaches["north"].model_copy(
        update={"vehicle_count": 1}
    )
    b.decide(f)
    assert (
        b.decide(advance(probe(config), Phase.NS_GREEN, 2)).applied_phase
        == Phase.NS_GREEN
    )
    assert (
        b.decide(advance(probe(config), Phase.NS_GREEN, 3)).applied_phase
        == Phase.NS_YELLOW
    )
