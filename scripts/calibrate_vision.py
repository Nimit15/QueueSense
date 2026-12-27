"""CPU detector timing and annotated image-space occupancy calibration."""

import json
import os
from collections import Counter, defaultdict
from pathlib import Path
from statistics import fmean
from time import perf_counter

import cv2
import numpy as np

from queuesense.core.config import load_config
from queuesense.core.pcu import queue_pcu
from queuesense.simulation.sumo_runner import save
from queuesense.vision.detector import PT, UVH26Detector, export_cpu
from queuesense.vision.roi import CapacityROI, coverage

FEEDS = Path("data/cctv_feeds")
EXIT = [(0.25, 0.35), (0.75, 0.35), (0.85, 0.8), (0.15, 0.8)]
UP = [(0.15, 0.8), (0.85, 0.8), (1, 1), (0, 1)]
STATES = ("CLEAR", "BLOCKED", "UNKNOWN")


def frames():
    labels = json.loads(
        Path("data/incoming/uvh26/UVH-26-Val/UVH-26-MV-Val.json").read_text(
            encoding="utf8"
        )
    )
    names = {i["id"]: i["file_name"] for i in labels["images"]}
    boxes = defaultdict(list)
    for a in labels["annotations"]:
        x, y, w, h = a["bbox"]
        boxes[names[a["image_id"]]].append((x, y, x + w, y + h))
    for source, step in [("uvh26", 1), ("chennai", 3), ("indiascene", 3)]:
        for path in json.loads((FEEDS / f"{source}_selected.json").read_text())[::step]:
            ref = None
            if source == "uvh26":
                assert Path(path).name in names.values()
                ref = boxes[Path(path).name]
            yield source, cv2.imread(path), ref
    video = cv2.VideoCapture(str(FEEDS / "fixed_cctv_intersection.mp4"))
    while True:
        ok, frame = video.read()
        if not ok:
            break
        yield "cctv", frame, None
    video.release()


def score(matrix):
    result = {}
    for s in STATES:
        tp = matrix[s][s]
        support = sum(matrix[s].values())
        predicted = sum(row[s] for row in matrix.values())
        precision = tp / predicted if predicted else None
        recall = tp / support if support else None
        result[s] = {
            "support": support,
            "precision": precision,
            "recall": recall,
            "f1": 2 * tp / (support + predicted) if support + predicted else None,
        }
    return result


def main():
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    import torch

    torch.set_num_threads(4)
    cv2.setNumThreads(1)
    config = load_config()
    onnx = UVH26Detector(export_cpu())
    pt = UVH26Detector(PT)
    torch.set_num_threads(4)
    matrix = {s: dict.fromkeys(STATES, 0) for s in STATES}
    sources = Counter()
    counts = Counter()
    timings = defaultdict(list)
    faults = defaultdict(Counter)
    for index, (source, frame, annotation) in enumerate(frames()):
        assert frame is not None
        sources[source] += 1
        for detector in (pt, onnx) if index % 2 == 0 else (onnx, pt):
            if not index:
                detector.detect(frame)
            start = perf_counter()
            detections = detector.detect(frame)
            timings[detector.backend_mode].append(1000 * (perf_counter() - start))
            if detector is onnx:
                objects = detections
        counts.update(obj.label for obj in objects)
        roi = CapacityROI(config, UP, EXIT)
        state = roi.observe(frame, objects, 0)["state"]
        if annotation is not None:
            h, w = frame.shape[:2]
            truth = (
                "BLOCKED"
                if coverage(annotation, EXIT, w, h) >= roi.threshold
                else "CLEAR"
            )
            matrix[truth][state] += 1
        # Health checks run before capacity decisions, including stale detections.
        blurred = cv2.resize(
            cv2.resize(frame, (12, 12), interpolation=cv2.INTER_AREA),
            frame.shape[1::-1],
        )
        for kind, img, age in [
            ("blackout", np.zeros_like(frame), 0),
            ("blur", blurred, 0),
            ("stale", frame, 4),
        ]:
            result = roi.observe(img, objects, 0, age)["state"]
            faults[kind][result] += 1
            matrix["UNKNOWN"][result] += 1
    latency = {k: fmean(v) for k, v in timings.items()}
    false_clear = sum(row["CLEAR"] for row in faults.values()) / sum(
        matrix["UNKNOWN"].values()
    )
    assert sources.total() >= 60 and min(latency.values()) > 0 and false_clear == 0
    breakdown = {
        k: {
            "detections": counts[k],
            "default_pcu": queue_pcu({k: counts[k]}, config, adjust=False),
        }
        for k in config.irc106_pcu
    }
    save(
        "vision_calibration",
        {
            "frames": sources.total(),
            "sources": sources,
            "model": PT.stem,
            "backend_mode": onnx.backend_mode,
            "timing": "4 CPU threads, 640 square, preprocess through NMS, one warmup per engine, excludes decode and ROI",
            "pytorch_cpu_ms_per_frame": latency["pytorch"],
            "onnx_cpu_ms_per_frame": latency["onnx"],
            "onnx_fps": 1000 / latency["onnx"],
            "class_breakdown": breakdown,
            "detections": counts.total(),
            "reference": "UVH-26 MV validation annotation union area in normalized trapezoid, not field congestion labels. Other clean sources timed and counted only. Faults applied to every source.",
            "exit_polygon": EXIT,
            "blocked_fraction": roi.threshold,
            "confusion_truth_by_prediction": matrix,
            "classification": score(matrix),
            "faults": faults,
            "false_clear_under_fault_rate": false_clear,
        },
    )


if __name__ == "__main__":
    main()
