from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from queuesense.agents.safety_watchdog import SafetyWatchdogAgent
from queuesense.api import server
from queuesense.controllers.selector import ContextAwareSelector
from queuesense.core.state import Phase, Regime, advance
from queuesense.shadow.passport import probe
from queuesense.simulation.live_corridor import LiveCorridorEngine


def test_lookahead_and_free_discharge(config):
    assert config.controllers.selector_v2.lookahead_s == 4

    def decide(out):
        frame = probe(
            config, exit_box_occupancy=0.36, expected_inflow=0.08, measured_outflow=out
        )
        frame.approaches["west"] = frame.approaches["west"].model_copy(
            update={"queue_pcu": 40}
        )
        return ContextAwareSelector(config).decide(frame)

    assert decide(0.08).applied_phase == Phase.NS_YELLOW
    assert decide(0.08).regime == Regime.CLEAR
    assert decide(0.04).regime == Regime.ELEVATED_RISK
    assert decide(0).regime == Regime.BLOCKED
    assert decide(0).applied_phase == Phase.NS_GREEN


@pytest.mark.parametrize("fault", ["stale", "both"])
def test_peer_assistance(fault):
    with closing(LiveCorridorEngine()) as e:
        e.camera_lost = True
        e.peer_age_s = 3
        e._decide()
        assert e.receipts["J1"].sensor_health == "PEER_ASSISTED"
        assert not e.watches["J1"].fallback
        assert e.snapshot()["kpis"]["exit_box_occupancy_j1"] is None
        if fault == "both":
            e.peer_camera_lost = True
        else:
            e.peer_age_s = 3.01
        e._decide()
        assert e.receipts["J1"].watchdog_fallback
        assert e.receipts["J1"].cdac_telemetry.fallback_active


def test_fairness_reserves_clearance(config):
    w = SafetyWatchdogAgent(config)
    state = probe(config).model_copy(update={"active_phase": Phase.EW_GREEN})
    for wait in range(78, 91):
        state.approaches["north"] = state.approaches["north"].model_copy(
            update={"max_wait_s": wait}
        )
        phase, _, _ = w.apply(state, Phase.EW_GREEN, stage=Phase.NS_GREEN)
        assert not w.mmu.trip
        if phase == Phase.NS_GREEN:
            break
        state = advance(state, phase, 1)
    assert phase == Phase.NS_GREEN and wait <= config.safety.max_wait_fairness_s


def test_stack_and_walk_interlocks():
    with closing(LiveCorridorEngine(scenario="peak_rush")) as e:
        for _ in range(60):
            e.step()
        e.set_bus(True)
        e.dispatch()
        e.weather = "rain"
        e._decide()
        start = e.snapshot()
        bus = next(v for v in start["vehicles"] if v["stalled"])
        assert start["stalled_bus"] == {"x": bus["x"], "z": bus["z"]}
        assert start["green_wave_active"]
        walk = clearance = False
        for i in range(1400):
            e.step()
            if i % 10:
                continue
            for j in e.snapshot()["junctions"].values():
                assert not j["mmu_trip"]
                for arm, cross in j["crosswalks"].items():
                    assert cross["waiting"] != cross["crossing"]
                    if cross["crossing"]:
                        assert j["phase"] == j["phase"].green
                        assert arm in j["phase"].opposite.directions
                        assert cross["progress"] == pytest.approx(j["elapsed"] / 12)
                        assert cross["walk_signal"] == (j["elapsed"] < 7)
                        walk |= cross["walk_signal"]
                        clearance |= not cross["walk_signal"]
                    else:
                        assert not cross["walk_signal"]
        assert walk and clearance and e.locks <= 1
        assert not any(v.kind == "ambulance" for v, *_ in e._poses())
        assert not any(
            a["fault_code"] == "MMU_INTERLOCK" for a in e.incidents.current()
        )


@pytest.mark.skipif(
    not (server.DIST / "index.html").exists(),
    reason="Build the optional frontend first",
)
def test_unified_origin_and_live_toggles(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DATABASE", tmp_path / "unified.db")
    with TestClient(server.app) as c:
        assert c.get("/").content == (server.DIST / "index.html").read_bytes()
        assert c.get("/api/state").is_success
        start = c.post(
            "/api/control", json={"scenario": "peak_rush", "paused": True}
        ).json()
        assert start["time_s"] == 28 and start["kpis"]["cleared_vehicles"] > 0
        state = c.post(
            "/api/control",
            json={
                "ambulance": True,
                "broken_bus": True,
                "camera_lost": True,
                "weather": "rain",
            },
        ).json()
        assert start["run_id"] == state["run_id"]
        assert state["stalled_bus"] and state["weather"] == "rain"
        assert state["junctions"]["J1"]["sensor_health"] == "PEER_ASSISTED"
        assert any(v["kind"] == "ambulance" for v in state["vehicles"])
        with c.websocket_connect("/ws/corridor") as ws:
            assert ws.receive_json()["run_id"] == state["run_id"]
        state = c.post(
            "/api/control", json={"camera_lost": False, "broken_bus": False}
        ).json()
        assert not state["stalled_bus"] and state["camera_ok"]
