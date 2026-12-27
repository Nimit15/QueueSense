"""Image-space capacity proxy. ROI coordinates are normalized to frame size."""

from collections import Counter

import cv2
import numpy as np

from queuesense.core.pcu import queue_pcu

from .health import CameraHealthMonitor, HealthStatus
from .tracker import DwellTracker


def polygon(points, w, h):
    return np.rint(np.array(points) * [w - 1, h - 1]).astype(np.int32)


def coverage(boxes, points, w, h):
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [polygon(points, w, h)], 1)
    area = cv2.countNonZero(mask)
    for x, y, u, v in boxes:
        cv2.rectangle(mask, (round(x), round(y)), (round(u), round(v)), 0, -1)
    return 1 - cv2.countNonZero(mask) / area


class CapacityROI:
    def __init__(self, config, upstream, exit_box, threshold=0.4):
        self.config = config
        self.upstream = upstream
        self.exit_box = exit_box
        self.threshold = threshold
        self.tracker = DwellTracker()
        self.monitor = CameraHealthMonitor()
        self.background = cv2.createBackgroundSubtractorMOG2(
            history=500, detectShadows=True
        )
        self.samples = 0

    def unknown(self, t, health=None):
        self.tracker.update([], t)
        return {
            "state": "UNKNOWN",
            "health": health,
            "queue_pcu": None,
            "occupancy": None,
            "stalled": None,
        }

    def process(self, frame, detector, t, age=0):
        """Streaming entry point. Reject bad input before calling inference."""
        health = self.monitor.assess(frame, t, age)
        image = self.monitor.enhance(frame, health)
        detections = detector.detect(image) if image is not None else []
        return self.observe(frame, detections, t, age, health=health)

    def observe(self, frame, detections, t, age=0, *, health=None):
        """Precomputed detections may be independent stills. Stream via process()."""
        health = health or CameraHealthMonitor().assess(frame, t, age)
        if (
            age > self.config.safety.stale_telemetry_s
            or health.status == HealthStatus.CRITICAL_UNKNOWN
        ):
            return self.unknown(t, health)

        h, w = frame.shape[:2]
        small = cv2.resize(frame, (320, 180))
        foreground = self.background.apply(
            small, learningRate=-1 if self.samples < 10 else 0.001
        )
        self.samples += 1

        def fraction(points):
            mask = np.zeros(foreground.shape, np.uint8)
            cv2.fillPoly(mask, [polygon(points, 320, 180)], 1)
            return (
                float((foreground[mask > 0] == 255).mean())
                if self.samples > 10
                else None
            )

        def inside(points):
            region = polygon(points, w, h)
            return [
                obj
                for obj in detections
                if cv2.pointPolygonTest(
                    region, ((obj.box[0] + obj.box[2]) / 2, obj.box[3]), False
                )
                >= 0
            ]

        queue = queue_pcu(
            Counter(obj.label for obj in inside(self.upstream)), self.config
        )
        stalled = self.tracker.update(inside(self.exit_box), t)
        occupied = max(
            coverage((obj.box for obj in detections), self.exit_box, w, h),
            fraction(self.exit_box) or 0.0,
        )
        upstream_area = fraction(self.upstream)
        # Keep PCUs in physical units. Either area or counted demand can flag a queue.
        demand = max(
            upstream_area or 0.0,
            min(1.0, queue / self.config.controllers.queue_pressure.q_norm),
        )
        return {
            "health": health,
            "upstream_foreground": upstream_area,
            "queue_pressure": demand,
            "state": "BLOCKED" if stalled or occupied >= self.threshold else "CLEAR",
            "queue_pcu": queue,
            "occupancy": occupied,
            "stalled": stalled,
        }


class ReplayMetrics:
    def __init__(self):
        self.values = None

    def update(self, count, occupancy):
        sample = (count, occupancy)
        if self.values is None:
            self.values = sample
        else:
            self.values = tuple(
                0.35 * new + 0.65 * old
                for new, old in zip(sample, self.values, strict=True)
            )
        return self.values
