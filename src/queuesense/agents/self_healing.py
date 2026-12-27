"""One supervised detector process per camera. Poll once per acquisition tick."""

import math
import multiprocessing as mp
from time import monotonic

import psutil

from queuesense.core.pcu import queue_pcu
from queuesense.vision.detector import Detection, UVH26Detector
from queuesense.vision.health import HealthStatus, WeatherCondition


def _serve(factory, inbox, output):
    try:
        detector = factory()
        output.send((True, "READY"))
        while True:
            frame = inbox.get()
            result = detector.detect(frame)
            output.send((True, result))
    except KeyboardInterrupt:
        return  # Ctrl+C is delivered to spawned workers on Windows.
    except Exception as exc:  # noqa: BLE001 - isolate arbitrary backend errors
        output.send((False, f"{type(exc).__name__}: {exc}"))
    finally:
        output.close()


class SelfHealingSupervisor:
    def __init__(
        self,
        junction_id,
        watchdog,
        roi,
        factory=UVH26Detector,
        *,
        timeout_s=1.5,
        startup_s=60,
        memory_mb=1024,
        clock=monotonic,
    ):
        self.junction_id, self.watchdog, self.roi = junction_id, watchdog, roi
        self.factory, self.timeout, self.limit, self.clock = (
            factory,
            timeout_s,
            memory_mb,
            clock,
        )
        self.worker = None
        self.stopping = False
        self.startup_s = startup_s
        self.failures = self.good = self.retry_at = 0
        self.optical_fault = None

    def _start(self):
        ctx = mp.get_context("spawn")
        self.inbox = ctx.Queue(maxsize=1)
        self.output, child = ctx.Pipe(duplex=False)
        self.worker = ctx.Process(
            target=_serve, args=(self.factory, self.inbox, child), daemon=True
        )
        self.worker.start()
        child.close()
        self.process = psutil.Process(self.worker.pid)
        try:
            if self._receive(self.startup_s, "startup") != "READY":
                raise RuntimeError("Missing detector readiness acknowledgement")
        except Exception:
            self.close()
            raise

    def close(self):
        if self.worker is not None:
            if self.worker.pid:
                if self.worker.is_alive():
                    self.worker.kill()
                self.worker.join()
            self.worker.close()
            self.inbox.cancel_join_thread()
            self.inbox.close()
            self.output.close()
            self.worker = None

    def _receive(self, timeout, stage):
        deadline = monotonic() + timeout
        while True:
            if self.stopping:
                raise InterruptedError("Supervisor stopping")
            if not self.worker.is_alive() and not self.output.poll():
                raise RuntimeError(f"worker exit {self.worker.exitcode}")
            if self.worker.is_alive():
                rss = self.process.memory_info().rss
                if rss > self.limit * 1024**2:
                    raise MemoryError(f"RSS {rss} bytes exceeds {self.limit} MiB")
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError(f"no {stage} heartbeat within {timeout}s")
            if self.output.poll(min(remaining, 0.025)):
                ok, objects = self.output.recv()
                if not ok:
                    raise RuntimeError(objects)
                return objects

    def _infer(self, frame):
        if self.worker is None:
            self._start()
        if not self.worker.is_alive():
            raise RuntimeError(f"worker exit {self.worker.exitcode}")
        self.inbox.put_nowait(frame)
        objects = self._receive(self.timeout, "inference")
        if not isinstance(objects, list):
            raise TypeError("corrupt detection list")
        h, w = frame.shape[:2]
        for obj in objects:
            if not isinstance(obj, Detection) or not 0 <= obj.confidence <= 1:
                raise ValueError("corrupt detection")
            x, y, u, v = obj.box
            if not all(map(math.isfinite, obj.box)) or not (
                0 <= x < u <= w and 0 <= y < v <= h
            ):
                raise ValueError("invalid bounding box")
            queue_pcu({obj.label: 1}, self.roi.config)
        return objects

    def _alert(self, t, code, cause, action, mode, severity="CRITICAL"):
        self.watchdog.alert(
            timestamp_s=t,
            junction_id=self.junction_id,
            severity=severity,
            fault_code=code,
            root_cause=cause,
            auto_fix_action=action,
            current_safety_mode=mode,
        )

    def step(self, frame, t, age=0):
        try:
            health = self.roi.monitor.assess(frame, t, age)
            image = self.roi.monitor.enhance(frame, health)
            if health.status == HealthStatus.CRITICAL_UNKNOWN:
                self.good = 0
                if self.optical_fault != health.condition:
                    code = (
                        "DENSE_FOG_FALLBACK"
                        if health.condition == WeatherCondition.DENSE_FOG_WHITEOUT
                        else "RTSP_DROP"
                    )
                    self._alert(
                        t,
                        code,
                        health.condition,
                        "Reject frame and count watchdog strike",
                        "UNKNOWN",
                    )
                self.optical_fault = health.condition
                return self.roi.observe(frame, [], t, age, health=health)
            if self.clock() < self.retry_at:
                return self.roi.unknown(t)
            objects = self._infer(image)
            result = self.roi.observe(frame, objects, t, age, health=health)
        except Exception as exc:  # noqa: BLE001 - isolate arbitrary backend errors
            self.watchdog.isolated.add(self)
            self.watchdog.fallback = True
            self.watchdog.good = self.good = 0
            self.close()
            delay = min(1.0, 0.05 * 2 ** min(self.failures, 5))
            self.retry_at = self.clock() + delay
            self.failures += 1
            self._alert(
                t,
                "VISION_CRASH",
                f"{type(exc).__name__}: {exc}",
                f"Isolate detector and restart after {delay:g}s",
                "FIXED_TIME",
            )
            return self.roi.unknown(t)
        if result["state"] == "UNKNOWN" or health.status != HealthStatus.HEALTHY:
            self.good = 0
        else:
            self.good += 1
        if self.good >= 3 and (self.failures or self.optical_fault):
            self.watchdog.isolated.discard(self)
            self.failures = 0
            self.optical_fault = None
            self._alert(
                t,
                "AUTO_RECOVERED",
                "Three consecutive healthy frames",
                "Release camera interlock",
                "ADAPTIVE" if not self.watchdog.isolated else "FIXED_TIME",
                "INFO",
            )
        return result
