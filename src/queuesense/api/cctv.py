"""On-demand inference on the fixed-camera recording used for calibration."""

from base64 import b64encode
from dataclasses import asdict
from time import monotonic, perf_counter, sleep

import cv2

from queuesense.core.config import load_config
from queuesense.core.pcu import queue_pcu
from queuesense.vision.detector import UVH26Detector, confirmed_detections
from queuesense.vision.health import CameraHealthMonitor
from queuesense.vision.roi import ReplayMetrics, coverage

# Same normalized image-space polygon as scripts/calibrate_vision.py.
EXIT = [(0.25, 0.35), (0.75, 0.35), (0.85, 0.8), (0.15, 0.8)]


class CameraReplay:
    def __init__(self, path):
        self.path = path
        self.monitor = CameraHealthMonitor()
        self.config = load_config()
        self.detector = self.video = None
        self.started = -1
        self.metrics = ReplayMetrics()
        self.previous = None

    def read(self):
        # Bound replay speed even when a client polls aggressively.
        sleep(max(0, self.started + 0.2 - monotonic()))
        if self.detector is None:
            self.detector = UVH26Detector(cpu_threads=3)
            self.video = cv2.VideoCapture(str(self.path))
        if monotonic() - self.started > 2:
            self.previous = None
            self.metrics = ReplayMetrics()
        if self.previous is None:
            # Prime confirmation with a real adjacent frame, including after rewind.
            self._read_frame()
        result = self._read_frame()
        if result["vehicle_count"] is None and self.previous is not None:
            return self._read_frame()
        return result

    def _read_frame(self):
        self.started = monotonic()
        ok, frame = self.video.read()
        if not ok:
            self.previous = None
            self.metrics = ReplayMetrics()
            self.video.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = self.video.read()
        if not ok:
            raise OSError("Recording unavailable")
        index = int(self.video.get(cv2.CAP_PROP_POS_FRAMES)) - 1
        for _ in range(round(self.video.get(cv2.CAP_PROP_FPS) / 5) - 1):
            self.video.grab()
        health = self.monitor.assess(frame, self.started)
        # The model letterboxes to 640. Send the matching viewport to the PiP
        # instead of encoding a full-HD frame for a 312 px display.
        h, w = frame.shape[:2]
        frame = cv2.resize(frame, (640, round(h * 640 / w)))
        image = self.monitor.enhance(frame, health)
        boxes = []
        count = elapsed = occupancy = total = None
        h, w = frame.shape[:2]
        if image is not None:
            start = perf_counter()
            raw = self.detector.detect(image)
            objects = list(confirmed_detections(raw, self.previous or []))
            priming = self.previous is None
            self.previous = raw
            elapsed = round((perf_counter() - start) * 1000, 2)
            boxes = [
                dict(
                    **asdict(obj),
                    pcu=queue_pcu({obj.label: 1}, self.config, adjust=False),
                )
                for obj in objects
            ]
            total = round(sum(b["pcu"] for b in boxes), 2)
            if not priming:
                count, occupancy = self.metrics.update(
                    len(objects), coverage((obj.box for obj in objects), EXIT, w, h)
                )
        else:
            self.previous = None
            self.metrics = ReplayMetrics()
        ok, jpeg = cv2.imencode(
            ".jpg", frame if image is None else image, [cv2.IMWRITE_JPEG_QUALITY, 85]
        )
        if not ok:
            raise OSError("JPEG encoding failed")
        return {
            "source": self.path.name,
            "frame_index": index,
            "width": w,
            "height": h,
            "jpeg": b64encode(jpeg).decode("ascii"),
            "detections": boxes,
            "vehicle_count": count,
            "pcu_sum": total,
            "exit_box_occupancy": occupancy,
            "health": asdict(health),
            "inference_ms": elapsed,
            "backend_mode": self.detector.backend_mode,
        }

    def close(self):
        if self.video is not None:
            self.video.release()
        self.detector = None
