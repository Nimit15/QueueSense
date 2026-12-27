"""Same 640 square input, confidence filter and class-aware NMS for both CPU engines."""

import ast
import shutil
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .tracker import iou

PT = Path("data/incoming/models/UVH-26-MV-YOLOv11-S.pt")
EXPORT = Path("results/raw/models") / PT.with_suffix(".onnx").name


@dataclass(frozen=True)
class Detection:
    label: str
    box: tuple[float, float, float, float]
    confidence: float


def export_cpu():
    from ultralytics import YOLO

    EXPORT.parent.mkdir(parents=True, exist_ok=True)
    local = EXPORT.with_suffix(".pt")
    shutil.copyfile(PT, local)
    model = YOLO(str(local))
    path = model.export(
        format="onnx", device="cpu", imgsz=640, simplify=False, opset=17
    )
    assert Path(path).resolve() == EXPORT.resolve()
    return EXPORT


class UVH26Detector:
    def __init__(self, path=None, *, synthetic=False, cpu_threads=4):
        if synthetic:
            self.backend_mode = "synthetic"
            return
        if path is None:
            path = next(
                (p for p in (PT.with_suffix(".onnx"), EXPORT, PT) if p.exists()), PT
            )
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(path)
        if path.suffix == ".onnx":
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.intra_op_num_threads = cpu_threads
            self.net = ort.InferenceSession(
                str(path), options, providers=["CPUExecutionProvider"]
            )
            self.names = ast.literal_eval(
                self.net.get_modelmeta().custom_metadata_map["names"]
            )
            self.input = self.net.get_inputs()[0].name
            self.backend_mode = "onnx"
        elif path.suffix == ".pt":
            from ultralytics import YOLO

            model = YOLO(str(path))
            self.names = model.names
            self.net = model.model.cpu().float().eval().fuse(verbose=False)
            self.backend_mode = "pytorch"
        else:
            raise ValueError(path)

    def detect(self, frame, threshold=0.25):
        if self.backend_mode == "synthetic":
            raise RuntimeError("No live backend configured")
        h, w = frame.shape[:2]
        scale = 640 / max(w, h)
        rw, rh = round(w * scale), round(h * scale)
        x, y = (640 - rw) // 2, (640 - rh) // 2
        canvas = np.full((640, 640, 3), 114, np.uint8)
        canvas[y : y + rh, x : x + rw] = cv2.resize(frame, (rw, rh))
        batch = (
            np.ascontiguousarray(
                canvas[:, :, ::-1].transpose(2, 0, 1)[None], dtype=np.float32
            )
            / 255
        )
        if self.backend_mode == "onnx":
            output = self.net.run(None, {self.input: batch})[0]
        else:
            import torch

            with torch.inference_mode():
                output = self.net(torch.from_numpy(batch))[0].numpy()
        assert output.shape[1] == 4 + len(self.names), output.shape
        pred = output[0].T
        pred = pred[pred[:, 4:].max(axis=1) >= threshold]
        if not len(pred):
            return []
        scores = pred[:, 4:].max(axis=1)
        classes = pred[:, 4:].argmax(axis=1)
        boxes = pred[:, :4].copy()
        boxes[:, :2] -= boxes[:, 2:] / 2
        keep = cv2.dnn.NMSBoxesBatched(
            boxes.tolist(), scores.tolist(), classes.tolist(), threshold, 0.45
        )
        boxes[:, 2:] += boxes[:, :2]
        boxes = (boxes - [x, y, x, y]) / scale
        boxes = boxes.clip(0, [w, h, w, h])
        return [
            Detection(
                self.names[int(i)].lower().replace("-", "_").replace(" ", "_"),
                tuple(map(float, boxes[k])),
                float(scores[k]),
            )
            for k in keep
            for i in [classes[k]]
        ]


def confirmed_detections(objects, previous):
    """Keep only real current boxes matched once in the preceding frame."""
    candidates = list(previous)
    for obj in sorted(objects, key=lambda o: -o.confidence):
        score, index = max(
            (
                (iou(obj.box, old.box), i)
                for i, old in enumerate(candidates)
                if old.label == obj.label
            ),
            default=(0, None),
        )
        if score >= 0.25:
            candidates.pop(index)
            yield obj
