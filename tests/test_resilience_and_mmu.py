import json
import sqlite3
from statistics import fmean
from time import monotonic, sleep

import numpy as np
import pytest
import yaml

from queuesense.agents.corridor_agent import CorridorCoordinatorAgent
from queuesense.agents.mmu_guard import SoftwareMMUGuard
from queuesense.agents.safety_watchdog import SafetyWatchdogAgent
from queuesense.agents.self_healing import SelfHealingSupervisor
from queuesense.agents.vision_agent import VisionAgent
from queuesense.controllers.selector import ContextAwareSelector
from queuesense.core.incidents import IncidentManager
from queuesense.core.state import Phase, Regime, advance
from queuesense.core.topology import JunctionTopology
from queuesense.shadow.passport import probe
from queuesense.simulation.sumo_runner import OUT, SIGNALS
from queuesense.vision.health import CameraHealthMonitor, HealthStatus, WeatherCondition
from queuesense.vision.roi import CapacityROI

FULL = [(0, 0), (1, 0), (1, 1), (0, 1)]


def image(seed=5):
    return np.random.default_rng(seed).integers(0, 256, (90, 160, 3), dtype=np.uint8)


@pytest.mark.parametrize("name,n", [("3-way", 3), ("4-way", 4), ("5-arm", 5)])
def test_topology(name, n, tmp_path):
    topology = JunctionTopology.preset(name)
    data = topology.model_dump(mode="json")
    a, b, *_ = data["arms"]
    data["arms"][a] = {"width_m": 7.5}
    data["arms"][b] = {"lanes": 6}
    for ext, encode in [("yaml", yaml.safe_dump), ("json", json.dumps)]:
        path = tmp_path / f"junction.{ext}"
        path.write_text(encode(data))
        loaded = JunctionTopology.load(path)
        assert len(loaded.arms) == n
        guard = SoftwareMMUGuard(loaded)
        for i, key in enumerate(loaded.phase_groups):
            for offset, color in [(0, "G"), (10, "Y"), (15, "R")]:
                heads = guard.indications(key, color)
                assert (
                    guard.apply(heads, 17 * i + offset) == heads and guard.trip is None
                )
    row = next(iter(data["conflict_matrix"].values()))
    row.pop()
    with pytest.raises(ValueError):
        JunctionTopology.model_validate(data)


@pytest.mark.parametrize("junction", ["J1", "J2"])
def test_sumo_topology(config, junction):
    topology = JunctionTopology.from_sumo(config.simulation.network, junction)
    assert len(topology.arms) == 4
    assert topology.conflict_matrix["0"] == set("2367")
    assert topology.phase_groups["0"] == set("0145")


@pytest.mark.parametrize("fault", ["conflicting", "dual", "skipped yellow"])
def test_trip(config, fault):
    w = SafetyWatchdogAgent(config)
    w.incidents = IncidentManager(":memory:")
    state = probe(config)
    w.apply(state, Phase.NS_GREEN)
    command = w.mmu.indications("EW")
    if fault == "conflicting":
        command["north"] = "G"
    elif fault == "dual":
        command["west"] = "GY"
    applied, reason, telemetry = w.apply(advance(state, Phase.NS_GREEN, 1), command)
    assert fault in reason and telemetry.fallback_active and applied == Phase.NS_GREEN
    (alert,) = w.incidents.events()
    assert (alert.fault_code, alert.severity) == ("MMU_INTERLOCK", "CRITICAL")
    w.incidents.close()


def test_short_clearances():
    guard = SoftwareMMUGuard(JunctionTopology.preset())
    guard.apply(guard.indications("NS"), 0)
    yellow = guard.indications("NS", "Y")
    red = guard.indications(None, "R")
    guard.apply(yellow, 10)
    assert guard.apply(red, 14.9) == yellow and guard.trip
    guard.apply(red, 15)
    assert guard.apply(guard.indications("EW"), 16.9) == red and guard.trip
    guard.apply(guard.indications("EW"), 17)
    assert guard.trip is None


def test_weather():
    frame = image()
    for img, expected in [
        (frame, "CLEAR"),
        (frame // 2 + 125, "LIGHT_HAZE"),
        (frame // 5, "NIGHT_LOW_LIGHT"),
        (frame // 40 + 240, "DENSE_FOG_WHITEOUT"),
        (frame * 0, "CAMERA_BLIND_OR_FROZEN"),
    ]:
        cam = CameraHealthMonitor()
        health = cam.assess(img, 0)
        assert health.condition == expected
        result = cam.enhance(img, health)
        if expected == "CLEAR":
            assert result is img
        elif expected in ("LIGHT_HAZE", "NIGHT_LOW_LIGHT"):
            assert (
                health.status == HealthStatus.DEGRADED_ENHANCED
                and not np.array_equal(result, img)
            )
        else:
            assert result is None and health.status == HealthStatus.CRITICAL_UNKNOWN
    cam = CameraHealthMonitor()
    for t in range(4):
        assert cam.assess(frame, t).condition == WeatherCondition.CLEAR
    assert cam.assess(frame, 3.1).status == HealthStatus.CRITICAL_UNKNOWN


def test_foreground_without_boxes(config):
    roi = CapacityROI(config, FULL, FULL)
    frame = image()
    for t in range(11):
        roi.observe(frame, [], t)
    result = roi.observe(255 - frame, [], 11)
    assert result["queue_pcu"] == 0 and result["queue_pressure"] > 0.4
    assert result["state"] == "BLOCKED"


class Detector:
    def detect(self, frame):
        if frame[0, 0, 0] == 0:
            raise ValueError("injected worker failure")
        if frame[0, 0, 0] == 1:
            return None
        if frame[0, 0, 0] == 2:
            sleep(10)
        return []


def supervisor(config, log, **kwargs):
    ctrl = ContextAwareSelector(config)
    ctrl.watchdog.incidents = log
    return ctrl, SelfHealingSupervisor(
        "J1", ctrl.watchdog, CapacityROI(config, FULL, FULL), Detector, **kwargs
    )


def test_recovery(config, tmp_path):
    path = tmp_path / "test.db"
    log = IncidentManager(path)
    assert log.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    now = 0
    ctrl, worker = supervisor(config, log, timeout_s=5, clock=lambda: now)
    vision = VisionAgent(config)
    state = probe(config)
    try:
        for t in range(4):
            frame = image(t)
            frame[0, 0, 0] = 0 if not t else 3
            result = worker.step(frame, t)
            receipt = ctrl.decide(vision.camera_state(state, "west", result))
            assert receipt.watchdog_fallback == (t < 3)
            assert (receipt.regime == Regime.UNKNOWN) == (t < 3)
            if t == 0:
                assert result["state"] == "UNKNOWN" and worker.worker is None
                start = monotonic()
                now = worker.retry_at
            state = advance(state, receipt.applied_phase, 1)
        print(
            f"Measured restart through three validated frames {monotonic() - start:.3f}s"
        )
    finally:
        worker.close()
        log.close()
    log = IncidentManager(path)
    failure, recovered = log.events()
    for event in log.events():
        print(event.model_dump_json())
    assert (
        failure.fault_code == "VISION_CRASH"
        and "injected worker failure" in failure.root_cause
    )
    assert recovered.fault_code == "AUTO_RECOVERED" and recovered.severity == "INFO"
    log.close()


@pytest.mark.parametrize(
    "pixel,kwargs,cause",
    [
        (1, {"timeout_s": 5}, "corrupt"),
        (2, {"timeout_s": 0.1}, "heartbeat"),
        (3, {"memory_mb": 1}, "RSS"),
    ],
)
def test_isolation(config, pixel, kwargs, cause):
    log = IncidentManager(":memory:")
    ctrl, worker = supervisor(config, log, **kwargs)
    frame = image()
    frame[0, 0, 0] = pixel
    try:
        assert worker.step(frame, 0)["state"] == "UNKNOWN"
        assert cause in log.events()[0].root_cause
        assert ctrl.decide(probe(config)).watchdog_fallback
    finally:
        worker.close()
        log.close()


def test_blind_strikes(config):
    log = IncidentManager(":memory:")
    ctrl, worker = supervisor(config, log)
    state = probe(config)
    for t in range(3):
        result = worker.step(image() // 40 + 240, t)
        state = VisionAgent(config).camera_state(state, "north", result)
        receipt = ctrl.decide(state)
        assert receipt.regime == Regime.UNKNOWN and receipt.watchdog_fallback == (
            t == 2
        )
        state = advance(state, receipt.applied_phase, 1)
    assert worker.worker is None and log.events()[0].fault_code == "DENSE_FOG_FALLBACK"
    log.close()


def test_override(config):
    c = CorridorCoordinatorAgent(config)
    log = IncidentManager(":memory:", capacity=5)
    for ctrl in c.controllers.values():
        ctrl.watchdog.incidents = log
    states = {j: probe(config, j) for j in c.controllers}
    c.override("FORCE_PHASE", 0, "J1", Phase.EW_GREEN)
    phases = []
    for t in range(12):
        if t == 2:
            c.override("ALL_RED_HOLD", t, "J1")
        if t == 10:
            c.override("RELEASE_TO_AUTO", t, "J1")
            c.override("CORRIDOR_PRIORITY", t)
        results = c.step(states)
        phases.append(results["J1"].applied_phase)
        states = {j: advance(s, results[j].applied_phase, 1) for j, s in states.items()}
    assert (
        phases == [Phase.NS_YELLOW] * 5 + [Phase.NS_ALL_RED] * 5 + [Phase.EW_GREEN] * 2
    )
    assert len(log.events()) == 5 and all(
        e.fault_code == "POLICE_OVERRIDE" for e in log.events()
    )
    c.override("RELEASE_TO_AUTO", 12)
    assert len(log.events()) == 5 and log.events()[0].timestamp_s == 10
    with pytest.raises(sqlite3.IntegrityError):
        log.db.execute("UPDATE incidents SET severity='WARN'")
    log.close()


def test_controller_repeated_invalid_vector(config):
    class InvalidController(ContextAwareSelector):
        def propose(self, state, messages=()):
            return Phase.EW_GREEN, {m: "G" for m in state.approaches}, Regime.CLEAR

    controller = InvalidController(config)
    log = controller.watchdog.incidents = IncidentManager(":memory:")
    state = probe(config)
    for _ in range(40):
        r = controller.decide(state)
        assert r.gated_phase is None and r.watchdog_fallback
        state = advance(state, r.applied_phase, 1)
    assert r.applied_phase == Phase.NS_ALL_RED
    assert controller.watchdog.mmu.flashing
    assert set(controller.watchdog.mmu.last.values()) == {"F"}
    assert log.events()[0].root_cause == "conflicting indications"
    log.close()


def test_physical_interlock(config):
    w = SafetyWatchdogAgent(config)
    log = w.incidents = IncidentManager(":memory:")
    topology = JunctionTopology.from_sumo(config.simulation.network, "J1")
    w.bind_signals(topology, SIGNALS)
    state = probe(config)
    w.apply(state, Phase.NS_GREEN)
    w.signal_plan[Phase.NS_YELLOW] = w.signal_plan[Phase.EW_GREEN]
    phase, reason, telemetry = w.apply(
        advance(state, Phase.NS_GREEN, 1), Phase.EW_GREEN
    )
    assert telemetry.fallback_active and reason == "skipped yellow"
    assert phase == Phase.NS_GREEN and w.mmu.last == w.signal_plan[phase]
    assert log.events()[0].fault_code == "MMU_INTERLOCK"
    log.close()


def test_tracked_preemption(config):
    c = CorridorCoordinatorAgent(config)
    states = {j: probe(config, j) for j in c.controllers}
    for t in range(58):
        arm = states["J1"].approaches["west"]
        states["J1"].approaches["west"] = arm.model_copy(
            update={"ambulance_present": t < 56, "ambulance_tracked": t < 56}
        )
        receipts = c.step(states)
        assert all(r.emergency_active == (t < 57) for r in receipts.values())
        if 16 <= t < 57:
            assert all(r.applied_phase == Phase.EW_GREEN for r in receipts.values())
        states = {
            j: advance(s, receipts[j].applied_phase, 1) for j, s in states.items()
        }
    assert all(r.applied_phase == Phase.EW_YELLOW for r in receipts.values())


def test_verified_artifacts():
    data = json.loads((OUT / "emergency_flush_summary.json").read_text())
    for name, row in data["rows"].items():
        samples = data["samples"][name]
        assert len(samples) == len(data["seeds"]) == 5
        for key, value in row.items():
            assert fmean(s[key] for s in samples) == value
        for trial in samples:
            assert trial["safety_violations"] == 0
            assert 0 < trial["entry_to_J2_exit_s"] <= trial["ambulance_travel_time_s"]
            if name == "queuesense_downstream_flush":
                assert trial["J2_green_lead_s"] > 0
    data = json.loads((OUT / "weather_resilience.json").read_text())
    assert data["frames"] > 0 and data["false_clear_under_whiteout"] == 0
    assert data["clahe_gamma_mean_ms"] > 0 and 0 < data["diagnostic_mean_ms"] < 5
    assert set(data["rows"]) == {"clear", "haze", "night", "rain", "whiteout", "freeze"}
    for name, row in data["rows"].items():
        assert sum(row["predictions"].values()) == data["frames"]
        assert row["accuracy"] == row["predictions"][row["expected"]] / data["frames"]
        if name in ("whiteout", "freeze"):
            assert row["accuracy"] == 1 and row["enhanced"] == 0
