"""Per-stream optical diagnostics on a fixed-size thumbnail."""

from dataclasses import dataclass
from enum import StrEnum

import cv2
import numpy as np


class WeatherCondition(StrEnum):
    CLEAR = "CLEAR"
    LIGHT_HAZE = "LIGHT_HAZE"
    MONSOON_RAIN = "MONSOON_RAIN"
    NIGHT_LOW_LIGHT = "NIGHT_LOW_LIGHT"
    DENSE_FOG_WHITEOUT = "DENSE_FOG_WHITEOUT"
    CAMERA_BLIND_OR_FROZEN = "CAMERA_BLIND_OR_FROZEN"


class HealthStatus(StrEnum):
    HEALTHY = "HEALTHY"
    DEGRADED_ENHANCED = "DEGRADED_ENHANCED"
    CRITICAL_UNKNOWN = "CRITICAL_UNKNOWN"


@dataclass(frozen=True)
class Health:
    condition: WeatherCondition
    status: HealthStatus
    fog_haze_score: float
    blur_rain_score: float
    glare_clip_score: float
    freeze_tamper_score: float


class CameraHealthMonitor:
    def __init__(self):
        self.previous = self.changed = None
        self.clahe = cv2.createCLAHE(2.0, (8, 8))

    def assess(self, frame, t, age=0):
        W, S = WeatherCondition, HealthStatus
        if frame is None or not frame.size:
            return Health(W.CAMERA_BLIND_OR_FROZEN, S.CRITICAL_UNKNOWN, 0, 0, 0, 1)
        small = cv2.resize(frame, (160, 90))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        value = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)[:, :, 2]
        mean, std = cv2.meanStdDev(gray)
        mean, std = mean.item(), std.item()
        low, high = np.percentile(gray, [2, 98])
        dark = cv2.erode(small.min(2), None, iterations=2).mean()
        fog = float((dark / 255 + 1 - (high - low) / max(high + low, 1)) / 2)
        variance = cv2.Laplacian(gray, cv2.CV_32F).var()
        blur = float(1 / (1 + variance / 700))
        glare = float(
            min(1, (value >= 250).mean() * (1 + max(0, high - value.mean()) / 128))
        )
        diff = 255 if self.previous is None else cv2.absdiff(gray, self.previous).mean()
        shifted = self.previous is not None and diff > 60
        if diff > 0.2:
            self.changed = t
        self.previous = gray
        stuck = max(age, t - self.changed)
        tamper = min(1, max(stuck / 3, float(shifted or std < 2)))
        if age > 3 or stuck > 3 or shifted or mean < 5:
            condition = W.CAMERA_BLIND_OR_FROZEN
        elif mean > 180 and (std < 10 or fog > 0.87):
            condition = W.DENSE_FOG_WHITEOUT
        elif std < 3 or variance < 8:
            condition = W.CAMERA_BLIND_OR_FROZEN
        elif mean < 65 or (mean < 100 and glare > 0.08):
            condition = W.NIGHT_LOW_LIGHT
        elif fog > 0.61:
            condition = W.LIGHT_HAZE
        elif blur > 0.42:
            condition = W.MONSOON_RAIN
        else:
            condition = W.CLEAR
        status = (
            S.CRITICAL_UNKNOWN
            if condition in (W.CAMERA_BLIND_OR_FROZEN, W.DENSE_FOG_WHITEOUT)
            else S.HEALTHY
            if condition == W.CLEAR
            else S.DEGRADED_ENHANCED
        )
        return Health(condition, status, fog, blur, glare, tamper)

    def enhance(self, frame, health):
        if health.status == HealthStatus.CRITICAL_UNKNOWN:
            return None
        if health.status == HealthStatus.HEALTHY:
            return frame
        lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
        light = self.clahe.apply(lab[:, :, 0])
        gamma = np.clip(
            np.log(0.5) / np.log(np.clip(light.mean() / 255, 0.01, 0.99)), 0.5, 1.6
        )
        lab[:, :, 0] = cv2.LUT(
            light, (255 * (np.arange(256) / 255) ** gamma).astype(np.uint8)
        )
        return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
