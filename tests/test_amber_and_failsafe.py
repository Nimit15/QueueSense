from contextlib import closing
from itertools import combinations

import pytest
from fastapi.testclient import TestClient

from queuesense.agents.corridor_agent import CorridorCoordinatorAgent
from queuesense.agents.safety_watchdog import SafetyWatchdogAgent
from queuesense.api import server
from queuesense.core.incidents import IncidentManager
from queuesense.core.state import Phase, advance
from queuesense.shadow.passport import probe
from queuesense.simulation.live_corridor import LiveCorridorEngine, overlap


def run(engine, seconds):
    for _ in range(round(seconds * 20)):
        engine.step()


@pytest.mark.parametrize(
    "mode,scenario,action",
    [
        ("normal_fixed", "normal", None),
        ("queuesense_v2", "exit_blocked", None),
        ("queuesense_v2", "ambulance", None),
        ("queuesense_v2", "normal", "FORCE_PHASE"),
        ("queuesense_v2", "normal", "ALL_RED_HOLD"),
        ("queuesense_v2", "camera_outage", None),
        ("queuesense_v2", "normal", "stop"),
    ],
)
def test_transition(mode, scenario, action):
    with closing(LiveCorridorEngine(mode, scenario)) as e:
        if action == "stop":
            e.set_stop(True)
        elif action:
            e.coordinator.override(action, 0, phase=Phase.NS_GREEN)
        for _ in range(65):
            if e.phase["J1"].name.endswith("YELLOW"):
                break
            run(e, 1)
        yellow = e.phase["J1"]
        assert yellow.name.endswith("YELLOW")
        for remaining in range(3, 0, -1):
            j = e.snapshot()["junctions"]["J1"]
            assert j["phase"] == yellow
            for arm, value in j["amber_countdown_s"].items():
                assert value == (remaining if arm in yellow.directions else None)
            run(e, 1)
        # Zero-delay empty-box clearance: either instant green or brief protective all-red.
        j = e.snapshot()["junctions"]["J1"]
        if j["phase"].endswith("ALL_RED"):
            assert set(j["amber_countdown_s"].values()) == {None}
            for _ in range(4):
                run(e, 0.5)
                j = e.snapshot()["junctions"]["J1"]
                if not j["phase"].endswith("ALL_RED"):
                    break
        if action == "ALL_RED_HOLD":
            assert j["phase"].endswith("ALL_RED")
        else:
            assert j["phase"].endswith("GREEN") or j["phase"] == "FLASHING_AMBER"


@pytest.mark.parametrize("occupied,extensions", [(0, 0), (3, 1), (8, 3)])
def test_dynamic_clearance(config, occupied, extensions):
    watch = SafetyWatchdogAgent(config)
    with closing(IncidentManager(":memory:")) as log:
        watch.incidents = log
        state = probe(config).model_copy(
            update={"active_phase": Phase.NS_ALL_RED, "phase_elapsed_s": 0}
        )
        for second in range(6):
            state = state.model_copy(
                update={"intersection_box_occupied": second < occupied}
            )
            phase, _, _ = watch.apply(state, Phase.EW_GREEN)
            if phase == Phase.EW_GREEN:
                break
            state = advance(state, phase, 1)
        assert phase == Phase.EW_GREEN and second == 2 + extensions
        assert [a.fault_code for a in log.events()] == ["ALL_RED_EXTENDED"] * extensions


def test_discharge_and_eta(config):
    c = CorridorCoordinatorAgent(config)
    leg = ("J1", "J2", "west")
    key = ("J1", "west")
    assert c.observe_flow(key, 1, 2, 8) == 8
    fast = c.travel_time(leg, 10)
    assert 0 < c.observe_flow(key, 1, 0, 0) < 8
    assert 0 < c.discharge[key] < 2 and c.travel_time(leg, 10) > fast
    with closing(LiveCorridorEngine(scenario="stalled_bus", weather="rain")) as e:
        run(e, 12)
        assert e.bus_failed
        assert e.coordinator.discharge[key] > 0
        assert (
            e.states["J1"].downstream["west"].measured_outflow
            == e.coordinator.flow[key] / 30
        )


def test_ambulance_occlusion_and_tie_break(config):
    c = CorridorCoordinatorAgent(config)
    for t in [0, 1, 2.5, 2.51]:
        states = {
            j: advance(probe(config, j), Phase.NS_GREEN, t) for j in c.controllers
        }
        for j, d, eta in [("J1", "west", 5), ("J2", "east", 3 if t == 0 else 5)]:
            states[j].approaches[d] = (
                states[j]
                .approaches[d]
                .model_copy(
                    update={
                        "ambulance_present": t <= 1,
                        "ambulance_eta_s": eta if t <= 1 else None,
                    }
                )
            )
        receipts = c.step(states)
        assert all(r.emergency_active == (t <= 2.5) for r in receipts.values())
        if t <= 2.5:
            assert c.priority_leg[0] == ("J2" if t == 0 else "J1")


def test_boot_and_caution_traffic():
    with closing(LiveCorridorEngine(cold_start=True)) as e:
        assert e.snapshot()["flashing_amber"]
        run(e, 3)
        assert not e.snapshot()["flashing_amber"]
        assert all(p.name.endswith("ALL_RED") for p in e.phase.values())
        run(e, 8)
        e.set_stop(True)
        run(e, 20)
        assert e.flash_logged
        for _ in range(200):
            e.step()
            assert not any(overlap(a, b) for a, b in combinations(e._poses(), 2))


def test_stop_restore_api(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DATABASE", tmp_path / "boot.db")
    with TestClient(server.app) as client:
        start = client.post("/api/fault/system-stop").json()
        assert start["system_stopped"]
        assert client.post("/api/fault/system-restore").status_code == 409
        with client.websocket_connect("/ws/corridor") as ws:
            while True:
                f = ws.receive_json()
                assert f["time_s"] < start["time_s"] + 25
                if f["flashing_amber"]:
                    break
        assert all(j["phase"] == "FLASHING_AMBER" for j in f["junctions"].values())
        assert f["alerts"][0]["title"] == "System Stopped · Flashing Amber Active"
        restore = client.post("/api/fault/system-restore").json()
        with client.websocket_connect("/ws/corridor") as ws:
            f = restore
            while f["restoring"]:
                elapsed = f["time_s"] - restore["time_s"]
                assert elapsed < 7
                if elapsed < 2:
                    assert all(
                        j["phase"].endswith("ALL_RED") for j in f["junctions"].values()
                    )
                f = ws.receive_json()
        assert f["run_id"] == start["run_id"]
        assert f["alerts"][0]["title"] == "Smart Control Restored"


def test_zero_delay_empty_box_clearance():
    with closing(LiveCorridorEngine("normal_fixed", "normal")) as e:
        for lane in e.lanes.values():
            lane.clear()
        e.next_spawn = dict.fromkeys(e.next_spawn, 10000)
        run(e, 30)
        assert e.phase["J1"] == Phase.EW_YELLOW
        run(e, 3)
        assert e.phase["J1"] == Phase.NS_GREEN


def test_instant_empty_road_gap_out():
    with closing(LiveCorridorEngine("queuesense_v2", "normal")) as e:
        e.pedestrians = False
        for lane in e.lanes.values():
            lane.clear()
        e.next_spawn = dict.fromkeys(e.next_spawn, 10000)
        # Put a single waiting vehicle on side road (north approach to J1) while main road is empty.
        e.lanes["north", -42, 0].append(e._vehicle("car", -16, 0))
        e.since["J1"] = e.time - 2.0
        e._decide()
        assert e.phase["J1"] == Phase.EW_YELLOW
        run(e, 3)
        assert e.phase["J1"] == Phase.NS_GREEN


def test_fixed_countdown_normal_only():
    with (
        closing(LiveCorridorEngine("normal_fixed", "normal")) as fixed,
        closing(LiveCorridorEngine("queuesense_v2", "normal")) as smart,
    ):
        for j in fixed.snapshot()["junctions"].values():
            assert j["fixed_countdown_s"] is not None
            assert 0 < j["fixed_countdown_s"] <= 30
        for j in smart.snapshot()["junctions"].values():
            assert j["fixed_countdown_s"] is None


@pytest.mark.parametrize("fault", ["camera_lost", "dense_fog"])
def test_normal_fixed_immune_to_sensor_faults(fault):
    with (
        closing(LiveCorridorEngine("normal_fixed", "normal")) as fixed,
        closing(LiveCorridorEngine("queuesense_v2", "normal")) as smart,
    ):
        for e in (fixed, smart):
            if fault == "camera_lost":
                e.set_camera_lost(True)
            else:
                e.weather = "dense_fog"
            e._decide()
        f_snap = fixed.snapshot()
        assert not f_snap["kpis"]["watchdog_fallback"]
        for j in f_snap["junctions"].values():
            assert j["sensor_health"] == "HEALTHY"
            assert j["safety_mode"] == "FIXED_TIMER"
        run(smart, 5)
        s_snap = smart.snapshot()
        assert s_snap["kpis"]["watchdog_fallback"]
        for j in s_snap["junctions"].values():
            assert j["sensor_health"] == "BACKUP"
