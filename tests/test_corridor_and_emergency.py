import pytest

from queuesense.agents.corridor_agent import CorridorCoordinatorAgent
from queuesense.controllers.selector import ContextAwareSelector
from queuesense.core.state import Phase, advance
from queuesense.shadow.passport import flush_trace, probe


def test_isolation(config):
    s = ContextAwareSelector(config)
    with pytest.raises(ValueError):
        CorridorCoordinatorAgent(config, {"J1": s, "J2": s})
    c = CorridorCoordinatorAgent(config)
    frames = {
        "J1": probe(config, sensor_ok=False),
        "J2": probe(config, "J2", link_occupancy=0.9, stalled_lane_fraction=0.5),
    }
    for _ in range(3):
        r = c.step(frames)
    assert r["J1"].watchdog_fallback and not r["J2"].watchdog_fallback
    assert {m.msg_type for m in r["J1"].peer_messages} == {
        "SPILLBACK_WARN",
        "STALLED_LANE_ALERT",
    }


def test_flush(config):
    trace = flush_trace(config)
    assert trace[0]["J1"].peer_messages[0].msg_type == "EMERGENCY_FLUSH_REQ"
    assert trace[8]["J1"].peer_messages[0].msg_type == "FLUSH_READY"
    for j, n in [("J1", 8), ("J2", 0)]:
        phases = [r[j].applied_phase for r in trace]
        assert phases[: n + 8] == [Phase.NS_GREEN] * n + [Phase.NS_YELLOW] * 5 + [
            Phase.NS_ALL_RED
        ] * 2 + [Phase.EW_GREEN]


def test_recovery_and_timeout(config):
    c = CorridorCoordinatorAgent(config)
    frames = {"J1": probe(config, link_occupancy=0.8), "J2": probe(config, "J2")}
    frames["J1"].approaches["west"] = (
        frames["J1"]
        .approaches["west"]
        .model_copy(
            update={"ambulance_present": True, "ambulance_eta_s": 18, "queue_pcu": 50}
        )
    )
    for t in range(61):
        results = c.step(frames)
        r = results["J1"]
        assert r.emergency_active == (t < 45)
        if t in (0, 45):
            assert r.applied_phase == (Phase.NS_YELLOW if t == 0 else Phase.EW_YELLOW)
        if t == 52:
            assert r.applied_phase == Phase.NS_GREEN
        if t == 60:
            assert "recovery" not in r.human_explanation
        frames = {j: advance(f, results[j].applied_phase, 1) for j, f in frames.items()}


def test_hint(config):
    c = CorridorCoordinatorAgent(config)
    up = advance(probe(config), Phase.EW_GREEN, 1)
    up.approaches["west"] = up.approaches["west"].model_copy(
        update={"vehicle_count": 1}
    )
    for t in range(11):
        r = c.step(
            {
                "J1": advance(up, Phase.EW_GREEN, t),
                "J2": advance(probe(config, "J2"), Phase.NS_GREEN, t + 1),
            }
        )
        assert bool(r["J2"].peer_messages) == (t == 10)
    assert r["J2"].applied_phase == Phase.NS_YELLOW
    blocked = probe(config, "J2", exit_box_occupancy=0.9)
    assert (
        ContextAwareSelector(config)
        .decide(blocked, messages=r["J2"].peer_messages)
        .applied_phase
        == Phase.NS_GREEN
    )
