import json
from pathlib import Path

import numpy as np
import pytest

from queuesense.core.state import DIRECTIONS, Phase
from queuesense.shadow.replay import decode
from queuesense.vision.detector import EXPORT, PT, Detection, UVH26Detector
from queuesense.vision.roi import CapacityROI, coverage
from queuesense.vision.tracker import DwellTracker

FULL = [(0, 0), (1, 0), (1, 1), (0, 1)]


def test_explicit_backend(tmp_path):
    with pytest.raises(FileNotFoundError):
        UVH26Detector(tmp_path / "absent.onnx")
    detector = UVH26Detector(synthetic=True)
    assert detector.backend_mode == "synthetic"
    with pytest.raises(RuntimeError):
        detector.detect(None)


def test_union_and_dwell(config):
    frame = np.random.default_rng(1).integers(0, 256, (100, 100, 3), dtype=np.uint8)
    obj = Detection("two_wheeler", (30, 30, 39, 39), 0.9)
    assert coverage([obj.box, obj.box], FULL, 100, 100) == pytest.approx(0.01)
    roi = CapacityROI(config, FULL, FULL)
    for t in range(17):
        result = roi.observe(frame, [obj], t)
        assert result["queue_pcu"] == config.irc106_pcu[obj.label].high
        assert result["state"] == ("BLOCKED" if t > 15 else "CLEAR")
    assert roi.observe(frame, [obj], 17, age=3.1)["state"] == "UNKNOWN"
    assert roi.observe(frame, [obj], 18)["state"] == "CLEAR"
    assert roi.observe(np.zeros_like(frame), [], 19)["queue_pcu"] is None
    assert (
        roi.observe(frame, [Detection("bus", (0, 0, 95, 95), 1)], 20)["state"]
        == "BLOCKED"
    )


def test_motion_and_gap():
    tracker = DwellTracker()
    for t in range(30):
        assert not tracker.update([Detection("bus", (t, 0, 40 + t, 25), 1)], t)
    assert not tracker.update([Detection("bus", (29, 0, 69, 25), 1)], 55)


def test_shadow_decodes_actual_green(config):
    queues = json.dumps({d: [2, 3, 4, 5, 1] for d in DIRECTIONS})
    obs = json.dumps({d: [0.25, 0.1] for d in DIRECTIONS})
    row = [
        "22",
        "J1",
        "NS_ALL_RED",
        "2",
        "EW_GREEN",
        "CLEAR",
        "1",
        "0",
        "west",
        queues,
        obs,
    ]
    state, wasted, blocked = decode(row, config)
    assert state.active_phase == Phase.NS_ALL_RED and wasted and blocked == {"west"}
    assert state.approaches["west"].queue_pcu == 2
    assert state.downstream["south"].link_occupancy == 0.1
    with pytest.raises(AssertionError):
        decode([*row[:4], "NS_GREEN", *row[5:]], config)


@pytest.mark.skipif(not (PT.exists() and EXPORT.exists()), reason="Local detector weights required")
def test_cpu_backend_parity_when_assets_present():

    import cv2

    from queuesense.vision.tracker import iou

    manifest = Path("data/cctv_feeds/uvh26_selected.json")
    image = cv2.imread(json.loads(manifest.read_text())[0])
    engines = [UVH26Detector(path) for path in (PT, EXPORT)]
    assert [model.backend_mode for model in engines] == ["pytorch", "onnx"]
    assert engines[1].net.get_providers() == ["CPUExecutionProvider"]
    pt, ort = (model.detect(image) for model in engines)
    assert pt and ort
    for obj in pt:
        assert any(
            other.label == obj.label and iou(other.box, obj.box) > 0.95 for other in ort
        )
