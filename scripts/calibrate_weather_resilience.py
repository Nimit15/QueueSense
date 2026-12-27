"""Controlled optical injections on the local UVH-26 validation manifest."""

import json
from collections import Counter
from pathlib import Path
from statistics import fmean
from time import perf_counter

import cv2
import numpy as np

from queuesense.core.config import load_config
from queuesense.simulation.sumo_runner import save
from queuesense.vision.health import CameraHealthMonitor, HealthStatus
from queuesense.vision.health import WeatherCondition as W
from queuesense.vision.roi import CapacityROI


def variants(image, rng):
    yield "clear", W.CLEAR, image
    yield "haze", W.LIGHT_HAZE, cv2.convertScaleAbs(image, alpha=0.48, beta=125)
    h, w = image.shape[:2]
    rain = image.copy()
    for x, y in rng.integers((0, 0), (w, h), size=(2500, 2)):
        cv2.line(rain, (x, y), (x - 6, y + 28), (205, 205, 205), 2)
    yield "rain", W.MONSOON_RAIN, cv2.GaussianBlur(rain, (31, 31), 7)
    night = cv2.convertScaleAbs(image, alpha=0.18)
    for x in (0.35, 0.6):
        cv2.circle(night, (int(w * x), int(h * 0.7)), h // 14, (255, 255, 255), -1)
    yield "night", W.NIGHT_LOW_LIGHT, night
    yield (
        "whiteout",
        W.DENSE_FOG_WHITEOUT,
        cv2.convertScaleAbs(image, alpha=0.035, beta=240),
    )
    yield "freeze", W.CAMERA_BLIND_OR_FROZEN, image


def main():
    paths = json.loads(Path("data/cctv_feeds/uvh26_selected.json").read_text())
    full = [(0, 0), (1, 0), (1, 1), (0, 1)]
    roi = CapacityROI(load_config(), full, full)
    rng = np.random.default_rng(42)
    diagnostics, enhancement = [], []
    rows = {}
    false_clear = 0
    for path in paths:
        image = cv2.imread(path)
        assert image is not None, path
        for name, expected, frame in variants(image, rng):
            monitor = CameraHealthMonitor()
            if name == "freeze":
                for t in range(4):
                    monitor.assess(frame, t)
            start = perf_counter()
            health = monitor.assess(frame, 4)
            diagnostics.append((perf_counter() - start) * 1000)
            row = rows.setdefault(
                name, {"expected": expected, "predictions": Counter(), "enhanced": 0}
            )
            row["predictions"][health.condition] += 1
            start = perf_counter()
            output = monitor.enhance(frame, health)
            if health.status == HealthStatus.DEGRADED_ENHANCED:
                enhancement.append((perf_counter() - start) * 1000)
                row["enhanced"] += 1
                assert output is not frame
            if name in ("whiteout", "freeze"):
                state = roi.observe(frame, [], 4, health=health)["state"]
                false_clear += int(name == "whiteout" and state == "CLEAR")
                assert state == "UNKNOWN" and output is None
    for row in rows.values():
        row["accuracy"] = row["predictions"][row["expected"]] / len(paths)
    report = {
        "source": "UVH-26 validation with synthetic corruptions",
        "frames": len(paths),
        "rows": rows,
        "diagnostic_mean_ms": fmean(diagnostics),
        "diagnostic_p95_ms": float(np.percentile(diagnostics, 95)),
        "clahe_gamma_mean_ms": fmean(enhancement),
        "false_clear_under_whiteout": false_clear / len(paths),
    }
    assert report["false_clear_under_whiteout"] == 0.0
    save("weather_resilience", report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
