import itertools
import json
import sqlite3
from contextlib import closing
from time import monotonic, sleep
from typing import get_args

import pytest
from fastapi.testclient import TestClient

from queuesense.api import server
from queuesense.simulation.live_corridor import LiveCorridorEngine, Scenario, Weather
from queuesense.vision.detector import EXPORT, PT


def advance(engine, seconds):
    for _ in range(seconds * 20):
        engine.step()


@pytest.mark.parametrize("scenario", get_args(Scenario))
@pytest.mark.parametrize("weather", get_args(Weather))
def test_conditions(scenario, weather):
    with closing(LiveCorridorEngine(scenario=scenario, weather=weather)) as e:
        advance(e, 6)
        state = e.snapshot()
        assert state["time_s"] == 6
        assert state["kpis"]["cleared_vehicles"] > 0
        fault = scenario == "camera_outage" or weather == "dense_fog"
        assert state["kpis"]["watchdog_fallback"] == fault
        assert (state["kpis"]["exit_box_occupancy_j1"] is None) == fault
        if fault:
            assert (
                "RTSP_DROP" if scenario == "camera_outage" else "DENSE_FOG_FALLBACK"
            ) in {a["fault_code"] for a in state["alerts"]}
        elif scenario == "stalled_bus":
            assert any(v["stalled"] and v["speed"] == 0 for v in state["vehicles"])
            assert e.states["J1"].downstream["west"].stalled_lane_fraction == 0.5
            assert state["kpis"]["active_regime"] == "ELEVATED_RISK"


def test_emergency_order_and_clearance():
    with closing(LiveCorridorEngine(scenario="ambulance")) as e:
        history = []
        for _ in range(40):
            history.append(tuple(e.phase.values()))
            advance(e, 1)
        assert ("EW_GREEN", "EW_GREEN") in history
        for phases in zip(*history):
            if "NS_YELLOW" in phases:
                start = phases.index("NS_YELLOW")
                assert phases[start : start + 3] == ("NS_YELLOW",) * 3
                after = phases[start + 3]
                assert after in ("NS_ALL_RED", "EW_GREEN")
        assert not any(v.kind == "ambulance" for lane in e.lanes.values() for v in lane)


def test_seed_and_blocked_crossings():
    with (
        closing(LiveCorridorEngine("normal_fixed", "exit_blocked", seed=9)) as fixed,
        closing(LiveCorridorEngine(scenario="exit_blocked", seed=9)) as adaptive,
    ):
        assert list(fixed.vehicles()) == list(adaptive.vehicles())
        assert adaptive.snapshot()["kpis"]["exit_box_occupancy_j2"] > 0.8
        for e in (fixed, adaptive):
            for _ in range(500):
                e.step()
                for lane in e.lanes.values():
                    for a, b in itertools.pairwise(lane):
                        assert a.s - a.half > b.s + b.half
            assert all(not w.mmu.trip for w in e.watches.values())
        assert adaptive.next_spawn == fixed.next_spawn
        assert all(fixed.box_locks.values()) and adaptive.locks == 0
        assert set(adaptive.phase.values()) == {"NS_GREEN"}


def test_camera_strikes():
    with closing(LiveCorridorEngine(scenario="camera_outage")) as e:
        advance(e, 1)
        assert e.watches["J1"].sensor_health == "PEER_ASSISTED"
        assert not e.watches["J1"].fallback
        advance(e, 4)
        assert e.watches["J1"].fallback
        assert e.watches["J1"].sensor_health == "BACKUP"


def test_bridge(tmp_path, monkeypatch):
    db = tmp_path / "log.db"
    monkeypatch.setattr(server, "DATABASE", db)
    with TestClient(server.app) as c:
        assert c.get("/health").json() == {"status": "ok"}
        assert c.get("/api/state").json()["vehicles"]
        with c.websocket_connect("/ws/corridor") as ws:
            a, b = ws.receive_json(), ws.receive_json()
            assert b["time_s"] - a["time_s"] == pytest.approx(0.05)
            assert b["receipts"]["J1"]["cdac_telemetry"]["heartbeat"] >= 1
        files = (server.ROOT / "results/v2_verified").glob("*.json")
        assert c.get("/api/benchmarks").json() == {
            p.stem: json.loads(p.read_text(encoding="utf8")) for p in files
        }
        bundle = server.ROOT / "frontend/src/data/verifiedBenchmarks.json"
        assert c.get("/api/benchmarks?include_costs=true").json() == json.loads(
            bundle.read_text(encoding="utf8")
        )
        assert c.post("/api/control", json={"weather": "unknown"}).status_code == 422
        state = c.post(
            "/api/control",
            json={
                "reset": True,
                "mode": "normal_fixed",
                "seed": 51,
                "scenario": "stalled_bus",
                "paused": True,
            },
        ).json()
        assert (
            state["paused"]
            and state["seed"] == 51
            and state["receipts"]["J1"]["controller_id"] == "A"
        )
        for action in ("FORCE_PHASE", "ALL_RED_HOLD", "RELEASE_TO_AUTO"):
            r = c.post(
                "/api/police-override",
                json={"action": action, "junction_id": "J1", "phase": "NS_GREEN"},
            )
            assert r.json()["alerts"][0]["fault_code"] == "POLICE_OVERRIDE"
        assert (
            c.post("/api/police-override", json={"action": "FORCE_PHASE"}).status_code
            == 422
        )
        assert c.post("/api/control", json={"mode": "queuesense_v2", "paused": False}).status_code == 200
        start = monotonic()
        state = c.post("/api/fault/vision-crash").json()
        assert state["kpis"]["watchdog_fallback"]
        assert state["receipts"]["J1"]["cdac_telemetry"]["fallback_active"]
        while state["kpis"]["watchdog_fallback"] and monotonic() - start < 2:
            sleep(0.025)
            state = c.get("/api/state").json()
        elapsed = monotonic() - start
        print(f"Live detector failover through watchdog release {elapsed:.3f}s")
        assert not state["kpis"]["watchdog_fallback"] and elapsed < 2
        with closing(sqlite3.connect(db)) as log:
            assert log.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            assert log.execute(
                "SELECT fault_code FROM incidents WHERE fault_code IN ('VISION_CRASH', 'AUTO_RECOVERED') ORDER BY rowid DESC LIMIT 2"
            ).fetchall() == [("AUTO_RECOVERED",), ("VISION_CRASH",)]


@pytest.mark.parametrize("scenario", get_args(Scenario))
def test_mixed_arrivals_and_routes(scenario):
    from collections import Counter

    with closing(LiveCorridorEngine(scenario=scenario)) as engine:
        assert {v["kind"] for v in engine.vehicles()} >= {
            "two_wheeler",
            "auto",
            "car",
            "bus",
        }
        kinds, routes = Counter(), Counter()
        for i in range(4000):
            v = engine._vehicle(engine._kind(), 0, lane=i % 2, route=True)
            kinds[v.kind] += 1
            routes[v.turn] += 1
            assert 0 < v.lateral_offset < 7
        for kind, share in zip(
            ["two_wheeler", "auto", "car", "bus"], [0.4, 0.2, 0.3, 0.1], strict=True
        ):
            assert kinds[kind] / 4000 == pytest.approx(share, abs=0.025)
        assert routes["left"] / 4000 == pytest.approx(0.15, abs=0.025)
        assert routes["right"] / 4000 == pytest.approx(0.12, abs=0.025)


def isolate(engine):
    engine.pedestrians = False
    for watch in engine.watches.values():
        watch.pedestrian = False
    for lane in engine.lanes.values():
        lane.clear()
    engine.next_spawn = dict.fromkeys(engine.next_spawn, 10000)


@pytest.mark.parametrize("kind", ["two_wheeler", "auto"])
def test_seepage_and_green_discharge(kind):
    from queuesense.core.state import Phase

    with closing(LiveCorridorEngine()) as e:
        isolate(e)
        lead = e._vehicle("car", -15)
        compact = e._vehicle(kind, -21)
        e.lanes["north", -42, 0].extend([lead, compact])
        advance(e, 6)
        assert compact in e.lanes["north", -42, 2]
        assert lead.s < compact.s
        assert 3.45 < compact.lateral_offset < 3.7
        while e.phase["J1"] != Phase.NS_GREEN and e.time < 30:
            advance(e, 1)
        advance(e, 2)
        assert compact.s > -11


@pytest.mark.parametrize("turn", ["left", "right"])
def test_turn_arc_and_red_yield(turn):
    from math import hypot

    from queuesense.core.state import Phase

    with closing(LiveCorridorEngine()) as e:
        isolate(e)
        lane = int(turn == "left")
        car = e._vehicle("car", -15, 3, lane)
        car.turn = turn
        e.lanes["north", -42, lane].append(car)
        dest, end = e._destination("north", "J1", car)
        if turn == "left":
            e.lanes[dest].append(e._vehicle("car", end, lane=1))
            e.lanes[dest][0].stalled = True
        advance(e, 2)
        assert not e.turning
        e.lanes[dest].clear()
        if turn == "right":
            while e.phase["J1"] != Phase.NS_GREEN and e.time < 30:
                advance(e, 1)
        last = next(e.vehicles())
        headings = set()
        for _ in range(180):
            e.step()
            now = next(e.vehicles())
            assert hypot(now["x"] - last["x"], now["z"] - last["z"]) < 0.8
            headings.add(now["heading"])
            last = now
            if car in e.lanes[dest]:
                break
        assert len(headings) > 20 and car in e.lanes[dest]


def test_bypass_and_rebalancing():
    with closing(LiveCorridorEngine(scenario="stalled_bus", pedestrians=False)) as e:
        bus, car = e.lanes["west", 0, 1][:2]
        offsets = []
        for _ in range(140):
            e.step()
            offsets.append(car.lateral_offset)
        assert max(abs(a - b) for a, b in itertools.pairwise(offsets)) < 0.09
        assert bus.stalled and car.s > bus.s + bus.half
        assert car in e.lanes["west", 0, 0]
        assert bus.wait == 0
        advance(e, 35)
        assert e.phase["J1"] != e.phase["J2"]


def test_stages_and_kerb_yield():
    with closing(LiveCorridorEngine(scenario="ambulance")) as e:
        car = e.lanes["west", 0, 0][-2]
        before = car.lateral_offset
        stages = []
        for _ in range(42):
            stages.append(e.snapshot()["kpis"]["emergency_stage"])
            advance(e, 1)
        assert car.lateral_offset > before
        assert list(dict.fromkeys(stages))[:3] == [
            "FLUSHING_J2",
            "CORRIDOR_CLEAR",
            "RECOVERY",
        ]


def test_split_stream_and_controls(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DATABASE", tmp_path / "split.db")
    with TestClient(server.app) as client:
        for scenario in get_args(Scenario):
            pair = client.post(
                "/api/control",
                json={
                    "scenario": scenario,
                    "view": "split",
                    "paused": True,
                    "reset": True,
                    "seed": 42,
                },
            ).json()
            a, b = pair["left"], pair["right"]
            assert a["seed"] == b["seed"]
            assert all(f["vehicles"] and f["kpis"]["cleared_vehicles"] for f in (a, b))
            assert a["mode"] == "normal_fixed" and b["mode"] == "queuesense_v2"
            assert a["time_s"] == b["time_s"] == server.WARMUP_SECONDS.get(scenario, 3)
            if scenario in ("normal", "peak_rush", "exit_blocked"):
                assert all(f["kpis"]["avg_wait_s"] > 0 for f in (a, b))
            if scenario in ("peak_rush", "exit_blocked"):
                for metric in ("avg_wait_s", "cleared_vehicles"):
                    assert a["kpis"][metric] != b["kpis"][metric]
            if scenario == "exit_blocked":
                assert b["kpis"]["exit_box_occupancy_j1"] >= 0.78
                assert b["receipts"]["J1"]["regime"] == "BLOCKED"
                assert b["receipts"]["J1"]["gate_intervened"]
        for weather in get_args(Weather):
            pair = client.post(
                "/api/control", json={"view": "split", "weather": weather}
            ).json()
            assert pair["left"]["weather"] == pair["right"]["weather"] == weather
        client.post("/api/control", json={"paused": False})
        with client.websocket_connect("/ws/corridor?view=split") as ws:
            frames = [ws.receive_json() for _ in range(3)]
            assert frames[0]["left"]["time_s"] < frames[-1]["left"]["time_s"]
            for pair in frames:
                assert pair["left"]["time_s"] == pair["right"]["time_s"]
                assert pair["left"]["seed"] == pair["right"]["seed"] == 42


@pytest.mark.parametrize("scenario", get_args(Scenario))
def test_demand_independent_of_policy(scenario, monkeypatch):
    # Compare actual requests at the source, including those still queued
    # off-map. Admissions depend on available space and may diverge.
    def record(engine):
        arrivals = []
        create = engine._vehicle

        def capture(*args, **kwargs):
            vehicle = create(*args, **kwargs)
            arrivals.append(
                (
                    engine.tick,
                    vehicle.id,
                    vehicle.kind,
                    vehicle.turn,
                    vehicle.lateral_offset,
                )
            )
            return vehicle

        monkeypatch.setattr(engine, "_vehicle", capture)
        return arrivals

    with (
        closing(LiveCorridorEngine("normal_fixed", scenario)) as fixed,
        closing(LiveCorridorEngine("queuesense_v2", scenario)) as adaptive,
    ):
        a, b = record(fixed), record(adaptive)
        for weather in get_args(Weather):
            fixed.weather = adaptive.weather = weather
            advance(fixed, 7)
            advance(adaptive, 7)
            assert a and a == b
            assert fixed.next_spawn == adaptive.next_spawn


@pytest.mark.parametrize("kind", ["auto", "two_wheeler"])
def test_filter_channel_width_and_zone(kind):
    from queuesense.simulation.live_corridor import FLEET

    with closing(LiveCorridorEngine()) as e:
        isolate(e)
        a, b = e.lanes["north", -42, 0], e.lanes["north", -42, 1]
        lead = e._vehicle("car", -15)
        rear = e._vehicle(kind, -43)
        outside = e._vehicle("car", -15, lane=1)
        lead.lateral_offset, outside.lateral_offset = 1.75, 5.35
        a.extend([lead, rear])
        b.append(outside)
        e._lateral()
        assert rear.target is None
        rear.s = -21
        for _ in range(120):
            e.step()
            for car in (lead, outside):
                if abs(rear.s - car.s) < rear.half + car.half:
                    assert (
                        abs(rear.lateral_offset - car.lateral_offset)
                        >= (FLEET[kind][1] + FLEET["car"][1]) / 2 + 0.09
                    )
        assert rear.s > lead.s and rear.s > outside.s


def test_bypass_convoy():
    with closing(LiveCorridorEngine(scenario="stalled_bus")) as e:
        bus, *convoy = e.lanes["west", 0, 1][:4]
        blinkers = set()
        for _ in range(240):
            e.step()
            blinkers.update(v.id for v in convoy if v.blinker == "right")
        assert bus.stalled
        for car in convoy:
            assert car.id in blinkers and car.s - car.half > bus.s + bus.half
            assert car.blinker is None


def test_discharge_eta():
    with closing(LiveCorridorEngine()) as e:
        isolate(e)
        for i in (0, 1):
            e.lanes["west", 0, i].extend(e._vehicle("car", s, 8, i) for s in (-39, -49))
        e._decide()
        hints = [
            m for m in e.receipts["J2"].peer_messages if m.msg_type == "GREEN_WAVE_HINT"
        ]
        assert len(hints) == 1 and hints[0].eta_s == pytest.approx(84 / 8)
        assert hints[0].from_junction == "J1" and hints[0].to_junction == "J2"


@pytest.mark.skipif(not PT.exists() and not EXPORT.exists(), reason="Local detector weights required")
def test_live_frame_and_shutdown(tmp_path, monkeypatch):
    import base64
    import threading

    import cv2
    import numpy as np

    monkeypatch.setattr(server, "DATABASE", tmp_path / "camera.db")
    with TestClient(server.app) as client:
        stream = server.app.state.stream
        payload = client.get("/api/cctv/frame").json()
        assert payload["backend_mode"] in {"onnx", "pytorch"}
        image = cv2.imdecode(
            np.frombuffer(base64.b64decode(payload["jpeg"]), np.uint8), 1
        )
        assert image.shape[:2] == (payload["height"], payload["width"])
        assert payload["inference_ms"] > 0 and payload["detections"]
        assert payload["health"]["status"] in {"HEALTHY", "DEGRADED_ENHANCED"}
        assert 0 <= payload["exit_box_occupancy"] <= 1
        assert payload["pcu_sum"] == pytest.approx(
            sum(o["pcu"] for o in payload["detections"])
        )
        assert all(len(o["box"]) == 4 and o["label"] for o in payload["detections"])
        start = monotonic()
    assert monotonic() - start < 1
    assert stream.shutdown.is_set() and not stream.clients
    assert not any(t.name.startswith("uvh26") for t in threading.enumerate())
    for engine in stream.engines.values():
        assert not engine.supervisor.worker and not engine.supervisor.spare.worker


def test_run_isolation_and_event_order(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DATABASE", tmp_path / "runs.db")
    with TestClient(server.app) as client:

        def change(**fields):
            return client.post("/api/control", json=fields).json()

        state = change(scenario="camera_outage")
        with client.websocket_connect("/ws/corridor") as ws:
            while ws.receive_json()["time_s"] <= state["time_s"]:
                pass
        client.post("/api/police-override", json={"action": "ALL_RED_HOLD"})
        log = client.get("/api/incidents").json()
        assert log == client.get("/api/state").json()["alerts"]
        assert log[0]["sim_time_s"] > log[-1]["sim_time_s"]
        assert all(
            a["run_id"] == state["run_id"] and a["title"] and a["summary"] for a in log
        )
        for update in (
            {"scenario": "normal"},
            {"mode": "normal_fixed"},
            {"reset": True},
        ):
            fresh = change(**update)
            assert fresh["run_id"] != state["run_id"]
            assert not fresh["alerts"] and not client.get("/api/incidents").json()
            with client.websocket_connect("/ws/corridor") as ws:
                current = ws.receive_json()
                assert current["run_id"] == fresh["run_id"] and not current["alerts"]
            client.post("/api/police-override", json={"action": "ALL_RED_HOLD"})
            state = fresh


@pytest.mark.parametrize(
    ("kind", "length"),
    [("bus", 11), ("two_wheeler", 2), ("auto", 2.8), ("car", 4.5), ("ambulance", 5.8)],
)
def test_lane_metres(kind, length):
    from queuesense.simulation.live_corridor import Vehicle

    v = Vehicle(1, kind, 7.5, 0)
    assert LiveCorridorEngine._density([v], 0, 15) == pytest.approx(length / 30)
    v.s = 15
    assert LiveCorridorEngine._density([v], 0, 15) == pytest.approx(length / 60)


def test_rolling_wait_includes_departures_once():
    with closing(LiveCorridorEngine()) as e:
        isolate(e)
        e.lanes["west", 0, 0].append(e._vehicle("car", 101, 8))
        e.lanes["west", 0, 0][0].wait = 8
        e.step()
        assert e.snapshot()["kpis"]["avg_wait_s"] == 8
        v = e._vehicle("car", -70)
        v.wait = 4
        e.lanes["west", 0, 0].append(v)
        assert e.snapshot()["kpis"]["avg_wait_s"] == 6
        e.tick += 1200
        e.step()
        assert not e.departures


def test_corner_speed_and_oncoming_gap():
    with closing(LiveCorridorEngine()) as e:
        isolate(e)
        v = e._vehicle("car", -55, 6)
        v.turn = "right"
        e.lanes["east", 0, 0].append(e._vehicle("car", 4, 12))
        assert not e._can_turn("west", "J1", v)
        e.lanes["east", 0, 0].clear()
        assert e._can_turn("west", "J1", v)
        e.turning.append([v, "west", "J1", 0.0])
        speeds = []
        for _ in range(200):
            e.step()
            speeds.append(v.speed)
            if not e.turning:
                break
        assert not e.turning
        assert min(speeds) < min(speeds[0], speeds[-1]) - 1


@pytest.mark.parametrize("scenario", ["stalled_bus", "normal"])
def test_swept_clearance(scenario):
    from queuesense.simulation.live_corridor import FLEET, overlap

    with closing(LiveCorridorEngine(scenario=scenario)) as e:
        shifts = set()
        for _ in range(300):
            e.step()
            poses = sorted(e._poses(), key=lambda pose: pose[1])
            for index, a in enumerate(poses):
                v = a[0]
                if v.target is not None:
                    shifts.add(v.kind)
                half_width = FLEET[v.kind][1] / 2
                assert 0.4 + half_width <= v.lateral_offset <= 7 - half_width
                for b in poses[index + 1 :]:
                    if b[1] - a[1] > 12:
                        break
                    assert not overlap(a, b)
        if scenario == "stalled_bus":
            assert "car" in shifts
        else:
            assert shifts & {"auto", "two_wheeler"}


def test_split_at_fifteen_seconds():
    with (
        closing(LiveCorridorEngine("normal_fixed", "exit_blocked")) as fixed,
        closing(LiveCorridorEngine(scenario="exit_blocked")) as smart,
    ):
        for e in (fixed, smart):
            advance(e, 15)
        assert all(fixed.box_locks.values()) and smart.locks == 0
        assert any(v["box_lock"] for v in fixed.vehicles())
        assert smart.cleared > fixed.cleared
        assert smart.total_wait < fixed.total_wait
        # The remaining queue can be older even as more vehicles get through.
        for e in (fixed, smart):
            waits = [v.wait for v, *_ in e._poses() if v.speed < 0.5 and not v.stalled]
            waits.extend(wait for _, wait in e.departures)
            assert e.snapshot()["kpis"]["avg_wait_s"] == round(sum(waits) / len(waits), 3)
            advance(e, 10)
        assert (
            smart.snapshot()["kpis"]["avg_wait_s"]
            < fixed.snapshot()["kpis"]["avg_wait_s"]
        )


def test_replay_confirm_and_smooth():
    from queuesense.vision.detector import Detection, confirmed_detections
    from queuesense.vision.roi import ReplayMetrics

    car = Detection("car", (0, 0, 12, 12), 0.8)
    moved = Detection("car", (1, 1, 13, 13), 0.9)
    ghost = Detection("bus", (40, 30, 60, 60), 0.9)
    assert not list(confirmed_detections([car], []))
    assert list(confirmed_detections([ghost, moved, car], [car])) == [moved]
    metrics = ReplayMetrics()
    assert metrics.update(10, 0.2) == (10, 0.2)
    assert metrics.update(20, 0.8) == pytest.approx((13.5, 0.41))
    assert metrics.update(10, 0.2) == pytest.approx((12.275, 0.3365))


@pytest.mark.parametrize("mode", ["normal_fixed", "queuesense_v2"])
def test_exit_blocked_physical_barrier_stops_vehicles(mode):
    from queuesense.simulation.live_corridor import EXIT_BLOCK_S

    with closing(LiveCorridorEngine(mode, "exit_blocked")) as e:
        for _ in range(160):
            e.step()
            for lane_key in (("west", 0, 0), ("west", 0, 1), ("west", 0, 2)):
                for v in e.lanes[lane_key]:
                    assert v.s + v.half <= EXIT_BLOCK_S + 1e-6


def test_box_conflict_blocks_perpendicular_traffic():
    from queuesense.core.state import Phase
    from queuesense.simulation.live_corridor import overlap, straight_pose

    with closing(LiveCorridorEngine("normal_fixed", "normal")) as e:
        isolate(e)
        e.phase["J2"] = Phase.NS_GREEN
        e.since["J2"] = e.time
        # Stalled eastbound/westbound car inside J2's crossing box (x = 42)
        stuck = e._vehicle("car", 42.0, 0.0, lane=0)
        stuck.stalled = True
        e.lanes["west", 0, 0].append(stuck)
        # Approaching northbound car on green NS axis heading toward J2 box
        cross = e._vehicle("car", -16.0, 6.0, lane=0)
        e.lanes["north", 42, 0].append(cross)
        for _ in range(120):
            e.step()
            assert not overlap(
                straight_pose(stuck, "west", 0),
                straight_pose(cross, "north", 42),
                margin=0.0,
            )
            assert cross.s + cross.half < 0.0

