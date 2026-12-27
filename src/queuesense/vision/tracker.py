"""Short-lived one-to-one IoU tracks. Reset dwell on motion or missing frames."""

from math import hypot


def iou(a, b):
    x, y, u, v = a
    lft, top, right, bottom = b
    common = max(0, min(u, right) - max(x, lft)) * max(0, min(v, bottom) - max(y, top))
    return common / max(1, (u - x) * (v - y) + (right - lft) * (bottom - top) - common)


class DwellTracker:
    def __init__(self):
        self.tracks = []
        self.last = None

    def update(self, detections, t):
        previous = (
            self.tracks if self.last is not None and 0 < t - self.last <= 3 else []
        )
        self.tracks = []
        self.last = t
        for obj in sorted(detections, key=lambda x: -x.confidence):
            x, y, u, v = obj.box
            anchor = ((x + u) / 2, (y + v) / 2)
            since = t
            overlap, index = max(
                (
                    (iou(obj.box, old.box), i)
                    for i, (old, _, _) in enumerate(previous)
                    if old.label == obj.label
                ),
                default=(0, None),
            )
            if overlap >= 0.5:
                _, origin, start = previous.pop(index)
                if hypot(origin[0] - anchor[0], origin[1] - anchor[1]) <= 2:
                    anchor, since = origin, start
            self.tracks.append((obj, anchor, since))
        return any(t - start > 15 for _, _, start in self.tracks)
