import json
from statistics import fmean
from xml.etree import ElementTree as ET

import pytest

from queuesense.core.pcu import queue_pcu
from queuesense.shadow.passport import PassportAuditor
from queuesense.simulation.sumo_runner import CONTROLLERS, OUT, SCENARIOS


def artifact(name):
    return json.loads((OUT / f"{name}.json").read_text())


def test_physical_passport(config):
    data = artifact("passport_sumo_v3")
    assert data["network"] == config.simulation.network
    assert data["approaches"] == config.simulation.receiving_links
    checks = PassportAuditor(config).run()
    assert len(checks) == 8 and checks == data["checks"] and all(checks.values())
    assert not data["missing"]
    detectors = ET.parse("sumo/network_v3/detectors.add.xml").findall(
        "laneAreaDetector"
    )
    assert len(detectors) == 16
    assert {
        x.get("lane")
        for x in detectors
        if x.get("length") == "45" and x.get("pos") == "0"
    } == {
        f"{edge}_{i}"
        for links in data["approaches"].values()
        for edge in links.values()
        for i in range(2)
    }


@pytest.mark.parametrize(
    "split,seeds", [("training", range(42, 52)), ("heldout", range(52, 54))]
)
def test_matrix(split, seeds):
    report = artifact("benchmark_summary")
    assert "negative wait delta = faster" in report["sign"]
    data = report[split]
    assert data["seeds"] == list(seeds)
    for scenario in (*SCENARIOS, "overall"):
        rows = data[scenario]
        assert set(rows) == set(CONTROLLERS) == {"A", "B", "C", "D1", "D2", "S"}
        for key, row in rows.items():
            assert row["std_wait_s"] >= 0 and row["gate_interventions"] >= 0
            regimes = row["regime_distribution"]
            assert set(regimes) == {"CLEAR", "ELEVATED_RISK", "BLOCKED", "UNKNOWN"}
            assert (
                sum(regimes.values()) == pytest.approx(100)
                and min(regimes.values()) >= 0
            )
            for metric in (
                "mean_wait_s",
                "p95_wait_s",
                "throughput_veh",
                "box_lock_steps",
                "max_continuous_spillback_s",
            ):
                assert row[metric] >= 0
                assert row["paired_S_minus_baseline_" + metric] == pytest.approx(
                    rows["S"][metric] - row[metric]
                )
                if scenario == "overall":
                    assert row[metric] == fmean(data[s][key][metric] for s in SCENARIOS)


def test_incidents():
    emergency = artifact("emergency_flush_summary")
    assert emergency["seeds"] == list(range(42, 47))
    rows = emergency["rows"]
    assert set(rows) == {
        "no_preemption",
        "naive_local_preemption",
        "queuesense_downstream_flush",
    }
    for row in rows.values():
        assert row["safety_violations"] == 0
        assert row["ambulance_travel_time_s"] >= row["ambulance_wait_s"] >= 0
        assert row["ambulance_stops"] >= 0 and row["cross_street_recovery_delay_s"] >= 0
    flush = rows["queuesense_downstream_flush"]
    assert (
        min(
            flush[k] for k in ("J2_green_lead_s", "flush_request_s", "recovery_boost_s")
        )
        > 0
    )
    bus = artifact("stalled_bus_summary")["rows"]
    assert set(bus) == {"normal_fixed", "blind_pressure_C", "queuesense_v2"}
    for row in bus.values():
        assert row["mean_wait_s"] >= 0 and row["box_lock_steps"] >= 0
        assert row["corridor_throughput_veh"] > 0 and row["stopped_s"] == 180


def test_replay():
    data = artifact("shadow_replay_summary")
    matrix = artifact("benchmark_summary")
    assert data["seeds"] == matrix["training"]["seeds"]
    for s in SCENARIOS:
        for baseline in ("A", "C"):
            row = data["scenarios"][s][baseline]
            count = row["shadow_decision_receipts_count"]
            assert count == 2 * (matrix["duration_s"] - matrix["warmup_s"])
            assert 0 <= row["gate_interventions_shadow"] <= count
            wasted = row["wasted_green_on_blocked_exit_seconds"]
            assert wasted == matrix["training"][s][baseline]["box_lock_steps"]
            assert 0 <= row["one_step_avoided_seconds"] <= wasted
            if s in ("surge", "bottleneck"):
                assert (
                    row["one_step_avoided_seconds"] > 0
                    and row["gate_interventions_shadow"] > 0
                )


def test_calibration(config):
    data = artifact("vision_calibration")
    assert data["frames"] == sum(data["sources"].values()) >= 60
    assert data["backend_mode"] == "onnx" and data["pytorch_cpu_ms_per_frame"] > 0
    assert data["onnx_cpu_ms_per_frame"] > 0
    assert data["onnx_fps"] == pytest.approx(1000 / data["onnx_cpu_ms_per_frame"])
    assert data["false_clear_under_fault_rate"] == 0
    for kind in ("blackout", "blur", "stale"):
        row = data["faults"][kind]
        assert sum(row.values()) == data["frames"] and not row.get("CLEAR")
    assert (
        data["detections"]
        == sum(r["detections"] for r in data["class_breakdown"].values())
        > 0
    )
    for k, r in data["class_breakdown"].items():
        assert r["default_pcu"] == queue_pcu({k: r["detections"]}, config, adjust=False)
    matrix = data["confusion_truth_by_prediction"]
    for k in ("CLEAR", "BLOCKED", "UNKNOWN"):
        row = data["classification"][k]
        tp = matrix[k][k]
        predicted = sum(r[k] for r in matrix.values())
        assert row["support"] == sum(matrix[k].values()) > 0
        assert row["precision"] == (tp / predicted if predicted else None)
        assert row["recall"] == tp / row["support"]
        assert row["f1"] == 2 * tp / (row["support"] + predicted)
