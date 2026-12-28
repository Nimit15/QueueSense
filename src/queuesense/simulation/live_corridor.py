"""Mixed, left-hand traffic. Lane coordinates increase with travel."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from math import atan2, ceil, cos, hypot, pi, sin, sqrt
from random import Random
from typing import Literal

import cv2
import numpy as np

from queuesense.agents.corridor_agent import CorridorCoordinatorAgent
from queuesense.agents.mmu_guard import SoftwareMMUGuard
from queuesense.agents.self_healing import SelfHealingSupervisor
from queuesense.agents.vision_agent import VisionAgent
from queuesense.controllers.fixed_time import FixedTimeController
from queuesense.core.config import load_config
from queuesense.core.incidents import IncidentManager
from queuesense.core.pcu import queue_pcu
from queuesense.core.state import DIRECTIONS, DownstreamObservation, Phase
from queuesense.core.topology import JunctionTopology
from queuesense.vision.detector import Detection
from queuesense.vision.health import HealthStatus
from queuesense.vision.roi import CapacityROI

Mode = Literal["normal_fixed", "queuesense_v2"]
Scenario = Literal[
    "normal", "peak_rush", "exit_blocked", "ambulance", "stalled_bus", "camera_outage"
]
Weather = Literal["clear", "rain", "dense_fog"]
DT = 0.05
CENTERS = {"J1": -42, "J2": 42}
BOX, STOP = 7, 11
EXIT_BLOCK_S = 68.0
# Live corridor zero-delay timing profile (independent of historical SUMO YAML).
LIVE_FIXED_GREEN_S = 30.0
LIVE_YELLOW_S = 3.0
LIVE_ALL_RED_STEP_S = 0.5
LIVE_MAX_ALL_RED_EXT_S = 2.0
LIVE_MIN_GREEN_SMART_S = 2.0
LIVE_MAX_GREEN_SMART_S = 45.0
LIVE_FAIRNESS_MAX_WAIT_S = 45.0
LIVE_NEIGHBOR_ASSIST_S = 4.0
LIVE_APPROACH_DETECT_M = 30.0
LIVE_WAIT_DETECT_M = 45.0
# Physical length, model width, acceleration, free speed, standstill gap (SI).
FLEET = {
    "two_wheeler": (2, 0.8, 3.2, 14, 1),
    "auto": (2.8, 1.45, 1.9, 11, 1.3),
    "car": (4.5, 1.8, 2.6, 15, 2),
    "bus": (11, 2.55, 1.3, 12, 2),
    "ambulance": (5.8, 2.1, 3, 18, 1.5),
}
HEADINGS = {"west": 0, "east": pi, "north": -pi / 2, "south": pi / 2}


@dataclass
class Vehicle:
    id: int
    kind: str
    s: float
    speed: float
    lateral_offset: float = 0
    turn: str = "through"
    target: float | None = None
    wait: float = 0
    stopped_s: float = 0
    stalled: bool = False
    reaction: float = 0
    intrusion: str | None = None
    locked: bool = False
    shift_start: float = 0
    progress: float = 0
    acceleration: float = 0
    amber_decision: tuple | None = None
    committed: bool = False

    @property
    def blinker(self):
        if self.target is not None:
            return "right" if self.target < self.lateral_offset else "left"
        return None if self.turn == "through" else self.turn

    def conflicts(self, other, offset=None):
        a = self.lateral_offset
        b = a if offset is None else offset
        c = other.lateral_offset
        d = other.target if other.target is not None else c
        margin = (FLEET[self.kind][1] + FLEET[other.kind][1]) / 2 + 0.09
        return max(min(a, b) - max(c, d), min(c, d) - max(a, b)) < margin

    @property
    def half(self):
        return FLEET[self.kind][0] / 2


def overlap(a, b, margin=0.04):
    """Separating axes of both oriented vehicle footprints."""
    v, x, z, yaw = a
    w, u, y, angle = b
    if abs(x - u) > v.half + w.half + 1 or abs(z - y) > v.half + w.half + 1:
        return False
    c, r = abs(cos(angle - yaw)), abs(sin(angle - yaw))
    for car, other, heading in ((v, w, yaw), (w, v, angle)):
        dx, dz = cos(heading), -sin(heading)
        width, across = FLEET[car.kind][1] / 2, FLEET[other.kind][1] / 2
        if (
            abs((x - u) * dx + (z - y) * dz)
            >= car.half + c * other.half + r * across + margin
        ):
            return False
        if (
            abs((x - u) * dz - (z - y) * dx)
            >= width + r * other.half + c * across + margin
        ):
            return False
    return True


def straight_pose(v, d, origin):
    sign = 1 if d in ("west", "north") else -1
    offset = sign * v.lateral_offset
    x, z = (origin + offset, sign * v.s) if origin else (sign * v.s, -offset)
    return v, x, z, HEADINGS[d]


def curve(v, d, j, t):
    """Cubic Bezier with axial end tangents, arc speed and local curvature."""
    side = 1 if v.turn == "left" else -1
    extent = STOP + v.half
    radius = extent - side * v.lateral_offset
    # Longer tangents keep the rear of a long vehicle clear of the kerb.
    k = 3 * (1 - (0.97 if side == 1 else 0.78))

    def component(u):
        return (
            radius * u * u * (k + (1 - k) * u),
            radius * u * (2 * k + 3 * (1 - k) * u),
            radius * (2 * k + 6 * (1 - k) * u),
        )

    a, du, ddu = component(1 - t)
    b, dv, ddv = component(t)
    forward = -extent + radius - a
    left = v.lateral_offset + side * b
    sign = 1 if d in ("west", "north") else -1
    dx, dz = (left, forward) if d in ("north", "south") else (forward, -left)
    speed = hypot(du, dv)
    pose = (v, CENTERS[j] + sign * dx, sign * dz, HEADINGS[d] + side * atan2(dv, du))
    return pose, speed, (du * ddv + dv * ddu) / speed**3


class LiveIncidents(IncidentManager):
    def __init__(self, path):
        super().__init__(path)
        self.recent = deque(maxlen=16)

    def record(self, **fields):
        alert = super().record(**fields)
        self.recent.appendleft(alert.public())
        return alert

    def current(self):
        return sorted(self.recent, key=lambda a: -a["sim_time_s"])


class RasterDetector:
    """Detect bright vehicle silhouettes on the simulated overhead camera."""

    def detect(self, frame):
        mask = cv2.inRange(frame, (202, 202, 202), (255, 255, 255))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        objects = []
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            kind = min(FLEET, key=lambda k: abs(FLEET[k][0] * 0.8 - w))
            objects.append(Detection(kind, (x, y, x + w, y + h), 1))
        return objects


class LiveSupervisor(SelfHealingSupervisor):
    """Keep a hot detector transport ready while the active worker serves frames."""

    def __init__(self, watchdog, roi):
        super().__init__("J1", watchdog, roi, RasterDetector)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.spare = SelfHealingSupervisor("J1", watchdog, roi, RasterDetector)
        self.ready = self.pool.submit(self.spare._start)
        try:
            super()._start()
            self.ready.result()
        except Exception:
            self.shutdown()
            raise

    def _start(self):
        # The parent still controls backoff, validation, isolation and recovery.
        self.ready.result()
        for attr in ("worker", "inbox", "output", "process"):
            setattr(self, attr, getattr(self.spare, attr))
        self.spare.worker = None
        self.ready = self.pool.submit(self.spare._start)

    def shutdown(self):
        self.spare.stopping = True
        self.pool.shutdown(cancel_futures=True)
        self.spare.close()
        self.close()


class LiveCorridorEngine:
    def __init__(
        self,
        mode: Mode = "queuesense_v2",
        scenario: Scenario = "normal",
        weather: Weather = "clear",
        seed=42,
        *,
        db_path=":memory:",
        supervised=False,
        transport=None,
        pedestrians=True,
        cold_start=False,
        initial_phase: Phase | None = None,
    ):
        self.config = load_config()
        self.mode, self.scenario, self.weather, self.seed = (
            mode,
            scenario,
            weather,
            seed,
        )
        self.paused = False
        self.bus_failed = False
        self.pedestrians = pedestrians
        self.camera_lost = False
        self.camera_lost_since: float | None = None
        self.peer_age_s = 0.0
        self.peer_camera_lost = False
        self.bus_requested = scenario == "stalled_bus"
        if scenario == "camera_outage":
            self.camera_lost = True
            self.camera_lost_since = 0.0
        self.tick = self.cleared = self.locks = self.serial = 0
        self.total_wait = 0
        self.departures = deque()
        self.box_locks = dict.fromkeys(CENTERS, 0)
        self.rng = Random(seed)
        self.drivers = Random(seed + 1)
        self.incidents = LiveIncidents(db_path)
        self.vision = VisionAgent(self.config)
        self.pcu = {k: queue_pcu({k: 1}, self.config, adjust=False) for k in FLEET}
        fixed = (
            {j: FixedTimeController(self.config) for j in CENTERS}
            if mode == "normal_fixed"
            else None
        )
        self.coordinator = CorridorCoordinatorAgent(self.config, fixed)
        self.watches = {j: c.watchdog for j, c in self.coordinator.controllers.items()}
        for j, w in self.watches.items():
            w.incidents = self.incidents
            w.live_mmu_managed = True
            w.mmu = SoftwareMMUGuard(
                JunctionTopology.preset(junction_id=j),
                yellow_s=LIVE_YELLOW_S,
                all_red_s=0.0,
                box_aware=True,
            )
        self.phase = dict.fromkeys(CENTERS, Phase.NS_GREEN)
        self.since = dict.fromkeys(CENTERS, 0)
        if scenario in ("normal", "peak_rush", "stalled_bus", "exit_blocked"):
            self.phase = dict.fromkeys(CENTERS, Phase.EW_GREEN)
        if initial_phase is not None:
            self.phase = dict.fromkeys(CENTERS, initial_phase)
        if scenario == "exit_blocked":
            # The obstruction is observed during an established main-road green.
            self.since = dict.fromkeys(CENTERS, -LIVE_MIN_GREEN_SMART_S)
        if scenario == "ambulance":
            self.since["J2"] = -LIVE_MIN_GREEN_SMART_S
        self._target_axis = {j: p.green.opposite for j, p in self.phase.items()}
        self._ext_limit = dict.fromkeys(CENTERS, 0.0)
        self.booting = cold_start
        if cold_start:
            self.phase = dict.fromkeys(CENTERS, Phase.NS_ALL_RED)
            self.since = dict.fromkeys(CENTERS, 0)
            for watch in self.watches.values():
                watch.booting = True
        for j, w in self.watches.items():
            w.last_phase = self.phase[j]
            w.mmu.apply(w._heads(self.phase[j]), 0.0)
            if cold_start:
                w.mmu.flash(0.0)
        self.lanes = {}
        self.pending = {}
        self.next_spawn = {}
        for d in DIRECTIONS:
            for origin in CENTERS.values() if d in ("north", "south") else [0]:
                for i in range(2):
                    key = d, origin, i
                    self.lanes[key] = []
                    self.pending[key] = deque()
                    self.next_spawn[key] = self.rng.randrange(1, 130)
                    self._populate(key)
                # A shared gap between the two nominal lanes, never a spawn source.
                self.lanes[d, origin, 2] = []
        self.turning = []
        self.reserved = []
        self.roi = CapacityROI(
            self.config,
            [(0, 0), (0.175, 0), (0.175, 0.5), (0, 0.5)],
            [(0.325, 0.4), (0.43, 0.4), (0.43, 0.5), (0.325, 0.5)],
        )
        self.supervisor = transport
        if transport:
            transport.watchdog = self.watches["J1"]
            transport.roi = self.roi
            transport.optical_fault = None
            transport.good = 0
        elif supervised:
            self.supervisor = LiveSupervisor(self.watches["J1"], self.roi)
        self.camera_ok = True
        self.previous_fault = None
        self.outflows = {}
        self.restore_pending = False
        self.stopped = self.flash_logged = self.restoring = False
        self._decide()

    def set_camera_lost(self, lost: bool):
        if lost == self.camera_lost:
            return
        self.camera_lost = lost
        self.camera_lost_since = self.time if lost else None

    def set_stop(self, stop):
        if self.mode == "normal_fixed":
            return
        self.restore_pending = False
        if stop == self.stopped:
            return
        if not stop and not self.flash_logged:
            raise ValueError("Wait for flashing amber before restoring")
        self.stopped = stop
        self.paused = False
        self.restoring = not stop
        self.coordinator.manual.clear()
        for j, w in self.watches.items():
            w.stop_requested = stop
            if not stop:
                w.mmu.restore(self.time)
                self.since[j] = self.time
                w.extension = w.extend_until = 0
        self.flash_logged = False

    def close(self):
        if self.supervisor:
            self.supervisor.shutdown()
        self.incidents.close()

    @property
    def time(self):
        return self.tick / 20

    def _kind(self):
        return self.rng.choices(list(FLEET)[:4], [40, 20, 30, 10])[0]

    def _vehicle(self, kind, s, speed=0, lane=0, route=False):
        self.serial += 1
        turn = "through"
        if route and self.rng.random() < (0.30 if lane else 0.24):
            turn = "left" if lane else "right"
        offset = 1.85 + 3.4 * lane + self.rng.uniform(-0.12, 0.12)
        offset = self._safe_offset(kind, offset)
        return Vehicle(self.serial, kind, s, speed, offset, turn)

    @staticmethod
    def _safe_offset(kind, offset):
        half_width = FLEET[kind][1] / 2
        return min(6.95 - half_width, max(0.45 + half_width, offset))

    def _populate(self, key):
        d, _, i = key
        lane = self.lanes[key]
        if d == "east" and self.scenario == "exit_blocked":
            # The return direction has light through demand.
            for pos in (74, 4, -72):
                lane.append(self._vehicle(self._kind(), pos, 6, i))
            return
        if key[1] and self.scenario == "exit_blocked":
            # A standing side-road platoon waiting for the established green to end.
            for pos in (-14, -21, -28, -35, -42, -49):
                kind = self._kind()
                lane.append(
                    self._vehicle("car" if kind == "bus" else kind, pos, lane=i)
                )
            return
        if d == "west" and self.scenario == "exit_blocked":
            # Compact standing queues on the receiving link and arterial.
            for start, end in [(int(EXIT_BLOCK_S) - 1, 49), (31, -35), (-54, -97)]:
                front = start
                while front - end >= 2:
                    kind = self._kind()
                    if FLEET[kind][0] > front - end:
                        kind = "two_wheeler"
                    length = FLEET[kind][0]
                    lane.append(self._vehicle(kind, front - length / 2, lane=i))
                    front -= length + 0.28
            return
        if d == "west" and self.scenario == "ambulance":
            for pos in range(27, -20, -8):
                kind = self._kind()
                lane.append(
                    self._vehicle("car" if kind == "bus" else kind, pos, lane=i)
                )
            lane.append(self._vehicle("auto", -57, lane=i))
            lane.append(self._vehicle("ambulance" if not i else "car", -68, 5, i))
            return
        if d == "west" and self.scenario == "stalled_bus":
            if i:
                lane.append(self._vehicle("bus", -6, 6, i))
                lane.append(self._vehicle("car", -26, 7, i))
                lane.append(self._vehicle("auto", -32, 6, i))
                lane.append(self._vehicle("two_wheeler", -38, 6, i))
            else:
                lane.append(self._vehicle("auto", 18, 5))
            for pos in (-56, -69, -82):
                lane.append(self._vehicle(self._kind(), pos, 5, i))
            return
        positions = [74, 21, -3, -25, -64, -83] if not key[1] else [32, -21, -41]
        if self.scenario == "peak_rush":
            if key[1]:
                positions = [38, -41] if not i else [38]
                self.next_spawn[key] += 300
            else:
                positions = [82, 63, 25, 9, -8, -24, -58, -72, -86]
        for pos in positions:
            lane.append(
                self._vehicle(
                    self._kind(),
                    pos + self.rng.uniform(-2, 2),
                    self.rng.uniform(4, 8),
                    i,
                    (pos < 0 or (not key[1] and pos < 30))
                    and (bool(key[1]) or self.scenario != "peak_rush"),
                )
            )

    def _spawn(self, key, limit):
        d, _, _ = key
        q = self.pending[key]
        if self.tick >= self.next_spawn[key]:
            # Peak commuters predominantly travel the length of the corridor.
            route = (
                bool(key[1]) or self.scenario != "peak_rush" or self.rng.random() < 0.25
            )
            q.append(self._vehicle(self._kind(), 0, lane=key[2], route=route))
            heavy = d == "west" and self.scenario in ("exit_blocked", "ambulance")
            if self.scenario == "peak_rush":
                self.next_spawn[key] += (
                    self.rng.randint(320, 600) if key[1] else self.rng.randint(34, 65)
                )
            else:
                self.next_spawn[key] += (
                    self.rng.randint(50, 94) if heavy else self.rng.randint(100, 240)
                )
        if q:
            lane = self.lanes[key]
            gap = lane[-1].s - lane[-1].half + limit if lane else 100
            if gap > 10 and all(
                w.s - w.half + limit > q[0].half + 0.25 or not q[0].conflicts(w)
                for k in range(3)
                for w in self.lanes[d, key[1], k]
            ):
                car = q.popleft()
                car.s = -limit
                car.speed = min(9, gap / 3)
                lane.append(car)

    def _traffic(self, j, d):
        horizontal = d in ("west", "east")
        center = CENTERS[j]
        stop = (center if d == "west" else -center) if horizontal else 0
        lanes = [self.lanes[d, 0 if horizontal else center, i] for i in range(3)]
        return stop, [v for lane in lanes for v in lane]

    @staticmethod
    def _density(cars, start, length):
        # Occupied lane-metres clipped to the measured two-lane section.
        used = sum(
            max(0, min(start + length, v.s + v.half) - max(start, v.s - v.half))
            for v in cars
        )
        return min(1, used / (2 * length))

    def dispatch(self):
        lane = self.lanes["west", 0, 0]
        tail = min(
            (v.s - v.half for i in range(3) for v in self.lanes["west", 0, i]),
            default=-65,
        )
        lane.append(self._vehicle("ambulance", min(-68, tail - 6), 4))
        lane.sort(key=lambda car: -car.s)

    def set_bus(self, enabled):
        self.bus_requested = enabled
        if not enabled:
            for v, *_ in self._poses():
                if v.kind == "bus":
                    v.stalled = False
            self.bus_failed = False
        elif not self.bus_failed:
            lane = self.lanes["west", 0, 1]
            # Choose a free section between the two stop lines.
            for x in sorted(range(-12, 24), key=abs):
                bus = Vehicle(0, "bus", x, 0, 5.25)
                if not any(
                    overlap(straight_pose(bus, "west", 0), p, 0.2)
                    for p in self._poses()
                ):
                    self.serial += 1
                    bus.id = self.serial
                    lane.append(bus)
                    lane.sort(key=lambda car: -car.s)
                    break
            else:
                bus = next((v for v in lane if v.kind == "bus" and abs(v.s) < 24), None)
                if bus is None:
                    return
            bus.turn = "through"
            bus.target = None
            bus.speed = 0
            bus.stalled = self.bus_failed = True

    def _observe(self, j):
        counts, metrics, roi = {}, {}, {}
        # Admit a new walk only at green onset with both crosswalks clear.
        p = self.phase[j]
        next_green = p.opposite if p.name.endswith("ALL_RED") else p.green
        call = (
            not self.stopped
            and not self.booting
            and self.pedestrians
            and (self.time == self.since[j] or p.name.endswith("ALL_RED"))
        )
        if call:
            call = not any(other == j for _, _, other, _ in self.turning)
            for arm in next_green.opposite.directions:
                center, vehicles = self._traffic(j, arm)
                if any(abs(v.s - center) < 10 + v.half for v in vehicles):
                    call = False
        for d in DIRECTIONS:
            s, cars = self._traffic(j, d)
            approaching = [v for v in cars if s - 70 < v.s < s - BOX]
            waits = [v.stopped_s for v in approaching]
            counts[d] = [v.kind for v in approaching if v.speed < 2]
            rescue = min(
                (
                    v
                    for v in cars
                    if (j, d) in (("J1", "west"), ("J2", "east"))
                    and v.kind == "ambulance"
                    and v.s - v.half < 42 + BOX
                ),
                key=lambda v: (max(0, s - v.s) / max(1, v.speed), v.id),
                default=None,
            )
            platoon = [
                v.speed
                for v in cars
                if -STOP <= v.s - s <= 12 and v.speed > 2 and v.turn == "through"
            ]
            metrics[d] = {
                "pedestrian_waiting": call,
                "platoon_speed": sum(platoon) / len(platoon)
                if len(platoon) >= 3
                else None,
                "corridor_length": CENTERS["J2"] - CENTERS["J1"]
                if d in ("east", "west")
                else None,
                "max_wait_s": max(waits, default=0),
                "mean_wait_s": sum(waits) / max(1, len(waits)),
                "ambulance_present": bool(rescue),
                "ambulance_tracked": bool(rescue),
                "ambulance_eta_s": max(0, s - rescue.s) / max(1, rescue.speed)
                if rescue
                else None,
                "stalled_vehicle": any(v.stalled for v in approaching),
            }
            available = (
                self.camera_ok
                or (j == "J1" and self.camera_lost and d != "west")
                or (j == "J2" and self.camera_lost and not self.peer_camera_lost)
            ) and self.weather != "dense_fog"
            if j == "J2" and self.peer_camera_lost:
                available = False
            length = 70 if s == -42 else 48
            # Fraction of the 30 lane-metres entering/leaving per second.
            # Free-moving vehicles traverse the section within the horizon.
            horizon = self.config.controllers.selector_v2.lookahead_s
            slow = [v for v in cars if s + BOX <= v.s < s + BOX + 25 and v.speed <= 3]
            inflow = sum(
                2 * v.half
                for v in cars
                if v.turn == "through"
                and 0 < s + BOX - v.s <= v.speed * horizon
                and any(v.conflicts(lead, v.target) for lead in slow)
            )
            # Measure occupied lane-metres crossing the far boundary
            # over the previous decision interval, including partial vehicles.
            edge = s + BOX + 15
            positions = {
                v.id: min(2 * v.half, max(0, v.s + v.half - edge)) for v in cars
            }
            then, previous, rate = self.outflows.get((j, d), (self.time, positions, 0))
            if self.time > then:
                vehicles = sum(
                    value > 0 and previous.get(key) == 0
                    for key, value in positions.items()
                )
                metres = sum(
                    max(0, value - previous.get(key, value))
                    for key, value in positions.items()
                )
                if available:
                    rate = self.coordinator.observe_flow(
                        (j, d), self.time - then, vehicles, metres
                    )
            self.outflows[j, d] = (self.time, positions, rate)
            roi[d] = {
                "expected_inflow": inflow / (30 * horizon),
                "measured_outflow": rate / 30,
                "link_id": self.config.simulation.receiving_links[j][d],
                "exit_box_occupancy": self._density(cars, s + BOX, 15)
                if available
                else None,
                "link_occupancy": self._density(cars, s + BOX, length)
                if available
                else None,
                "stalled_lane_fraction": sum(
                    v.stalled for v in cars if BOX < v.s - s < BOX + length
                )
                / 2,
            }
        state = self.vision.observe(
            j, self.time, self.phase[j], self.time - self.since[j], counts, roi, metrics
        )

        state = state.model_copy(
            update={"intersection_box_occupied": self.box_occupied(j)}
        )
        if j == "J2" and self.camera_lost:
            # J2 looks back along the shared approach to J1.
            start, cars = self._traffic("J1", "west")
            peer = DownstreamObservation(
                link_id=self.config.simulation.receiving_links["J1"]["west"],
                exit_box_occupancy=self._density(cars, start + BOX, 15),
                link_occupancy=self._density(cars, start + BOX, 70),
                age_s=self.peer_age_s,
                sensor_ok=state.valid(self.config.safety),
                stalled_lane_fraction=sum(v.stalled for v in cars if -35 < v.s < 35)
                / 2,
            )
            return state.model_copy(update={"upstream_link": peer})
        return state

    def box_occupied(self, j):
        for d in DIRECTIONS:
            center, cars = self._traffic(j, d)
            if any(abs(v.s - center) < BOX + v.half for v in cars):
                return True
        for entry in self.turning:
            if entry[2] == j:
                v, x, z, yaw = curve(*entry)[0]
                a, b = abs(cos(yaw)), abs(sin(yaw))
                half_width = FLEET[v.kind][1] / 2
                if (
                    abs(x - CENTERS[j]) < BOX + a * v.half + b * half_width
                    and abs(z) < BOX + b * v.half + a * half_width
                ):
                    return True
        return False

    def _camera(self):
        if self.scenario == "camera_outage" or self.camera_lost:
            return None
        rng = np.random.default_rng((self.seed + self.tick) % 2**32)
        if self.weather == "dense_fog":
            return rng.integers(230, 237, (90, 160, 3), dtype=np.uint8)
        frame = rng.integers(65, 181, (90, 160, 3), dtype=np.uint8)
        for i in range(2):
            for v in self.lanes["west", 0, i]:
                x = round(80 + v.s * 0.8)
                y = 42 - 3 * i
                cv2.rectangle(
                    frame,
                    (x - round(v.half * 0.8), y),
                    (x + round(v.half * 0.8), y + 1),
                    (240, 240, 240),
                    -1,
                )
        if self.weather == "rain":
            frame[:, :55] //= 2
            return cv2.GaussianBlur(frame, (5, 5), 1)
        return frame

    def poll_camera(self):
        frame = self._camera()
        if self.supervisor:
            supervisor = self.supervisor
            if supervisor.worker is None and not supervisor.ready.done():
                self.camera_ok = False
                return
            self.camera_ok = supervisor.step(frame, self.time)["state"] != "UNKNOWN"
        else:
            health = self.roi.monitor.assess(frame, self.time)
            self.camera_ok = health.status != HealthStatus.CRITICAL_UNKNOWN
            if not self.camera_ok and health.condition != self.previous_fault:
                self.watches["J1"].alert(
                    timestamp_s=self.time,
                    junction_id="J1",
                    severity="CRITICAL",
                    fault_code="RTSP_DROP" if frame is None else "DENSE_FOG_FALLBACK",
                    root_cause=health.condition,
                    auto_fix_action="Reject camera frame",
                    current_safety_mode="UNKNOWN",
                )
            self.previous_fault = None if self.camera_ok else health.condition

    def crash_vision(self):
        worker = self.supervisor.worker
        worker.kill()
        worker.join()
        # An asynchronous detector trip requests an immediate interlocked
        # decision, without advancing the world or shortening any clearance.
        self._decide()

    def _approach_stats(self, j: str, axis: Phase, range_m: float):
        count = 0
        max_wait = 0.0
        for d in axis.directions:
            s, cars = self._traffic(j, d)
            stop_line = s - STOP
            for v in cars:
                if v.stalled:
                    continue
                dist = stop_line - (v.s + v.half)
                if -2.0 <= dist <= range_m:
                    count += 1
                    max_wait = max(max_wait, v.wait)
        return count, max_wait

    def _peer_assist_active(self) -> bool:
        if (
            self.mode != "queuesense_v2"
            or not self.camera_lost
            or self.weather == "dense_fog"
            or self.peer_camera_lost
            or self.peer_age_s > 3.0
        ):
            return False
        since = self.camera_lost_since if self.camera_lost_since is not None else 0.0
        return (self.time - since) < LIVE_NEIGHBOR_ASSIST_S

    def _live_backup(self) -> bool:
        if self.mode != "queuesense_v2":
            return False
        if self.weather == "dense_fog":
            return True
        if self.camera_lost:
            return not self._peer_assist_active()
        return not self.camera_ok

    def _rescue_active(self) -> bool:
        if self.mode != "queuesense_v2":
            return False
        return any(
            v.kind == "ambulance" and v.s < 52
            for i in range(3)
            for v in self.lanes["west", 0, i]
        )

    def _schedule_live_phase(self, j: str, backup: bool, rescue: bool) -> Phase:
        p = self.phase[j]
        w = self.watches[j]
        elapsed = self.time - self.since[j]
        g = p.green
        opp = g.opposite
        axis = g.name.split("_")[0]
        yellow = Phase(axis + "_YELLOW")
        red = Phase(axis + "_ALL_RED")

        if w.mmu.flashing:
            return red

        # Normal Signal: blind 30s Green -> 3s Yellow -> instant Green (or brief box clear)
        if self.mode == "normal_fixed":
            if p == g:
                if elapsed >= LIVE_FIXED_GREEN_S:
                    self._target_axis[j] = opp
                    return yellow
                return p
            if p == yellow:
                if elapsed >= LIVE_YELLOW_S:
                    if not self.box_occupied(j):
                        self._ext_limit[j] = 0.0
                        return opp
                    self._ext_limit[j] = LIVE_ALL_RED_STEP_S
                    return red
                return p
            # Protective ALL_RED (0.5s increments, max 2.0s)
            if elapsed >= self._ext_limit[j]:
                if self.box_occupied(j) and self._ext_limit[j] < LIVE_MAX_ALL_RED_EXT_S:
                    self._ext_limit[j] = min(
                        LIVE_MAX_ALL_RED_EXT_S,
                        self._ext_limit[j] + LIVE_ALL_RED_STEP_S,
                    )
                    return p
                self._ext_limit[j] = 0.0
                return opp
            return p

        # QueueSense Smart AI
        manual_req = self.coordinator.manual.get(j)
        hold_red = bool(manual_req and manual_req.hold_red) or self.stopped
        force_target = (
            manual_req.target if manual_req and not manual_req.hold_red else None
        )

        if p == g:
            if self.stopped:
                self._target_axis[j] = opp
                return yellow
            if hold_red:
                if elapsed >= LIVE_MIN_GREEN_SMART_S:
                    self._target_axis[j] = opp
                    return yellow
                return p
            if force_target is not None:
                if force_target != g and elapsed >= LIVE_MIN_GREEN_SMART_S:
                    self._target_axis[j] = force_target
                    return yellow
                return p
            if backup:
                if elapsed >= LIVE_FIXED_GREEN_S:
                    self._target_axis[j] = opp
                    return yellow
                return p
            if rescue:
                if g != Phase.EW_GREEN and elapsed >= LIVE_MIN_GREEN_SMART_S:
                    self._target_axis[j] = Phase.EW_GREEN
                    return yellow
                return p
            if self.scenario == "exit_blocked" and g == Phase.EW_GREEN:
                if elapsed >= LIVE_MIN_GREEN_SMART_S:
                    self._target_axis[j] = Phase.NS_GREEN
                    return yellow
                return p

            active_count, _ = self._approach_stats(j, g, LIVE_APPROACH_DETECT_M)
            waiting_count, waiting_max_wait = self._approach_stats(
                j, opp, LIVE_WAIT_DETECT_M
            )

            # Anti-starvation fairness (<= 45s)
            if waiting_count > 0 and (
                waiting_max_wait >= LIVE_FAIRNESS_MAX_WAIT_S - 5.0
                or elapsed >= LIVE_MAX_GREEN_SMART_S
            ):
                self._target_axis[j] = opp
                return yellow

            # Instant empty-road gap-out after 2.0s anti-flicker floor
            if (
                active_count == 0
                and waiting_count > 0
                and elapsed >= LIVE_MIN_GREEN_SMART_S
            ):
                self._target_axis[j] = opp
                return yellow

            # Hold active green continuously if perpendicular road is empty
            if active_count > 0 and waiting_count == 0:
                return p

            # Both approaches have traffic: smart balancing
            if active_count > 0 and waiting_count > 0 and self.scenario != "exit_blocked":
                if waiting_count > active_count + 1 and elapsed >= 8.0:
                    self._target_axis[j] = opp
                    return yellow
                if elapsed >= 18.0:
                    self._target_axis[j] = opp
                    return yellow
            return p

        if p == yellow:
            if elapsed >= LIVE_YELLOW_S:
                next_axis = (
                    force_target
                    if force_target is not None
                    else Phase.EW_GREEN
                    if (rescue or self.restoring)
                    else self._target_axis.get(j, opp)
                )
                if self.stopped or hold_red:
                    self._ext_limit[j] = LIVE_ALL_RED_STEP_S
                    self._target_axis[j] = next_axis
                    return red
                if not self.box_occupied(j):
                    # Zero dead delay when box is clear!
                    self._ext_limit[j] = 0.0
                    return next_axis
                self._ext_limit[j] = LIVE_ALL_RED_STEP_S
                self._target_axis[j] = next_axis
                return red
            return p

        # ALL_RED protective clearance (0.5s steps, max 2.0s)
        if elapsed < self._ext_limit[j]:
            return p
        if self.box_occupied(j) and self._ext_limit[j] < LIVE_MAX_ALL_RED_EXT_S:
            self._ext_limit[j] = min(
                LIVE_MAX_ALL_RED_EXT_S,
                self._ext_limit[j] + LIVE_ALL_RED_STEP_S,
            )
            return p
        if self.stopped:
            w.mmu.flash(self.time)
            return red
        if hold_red:
            return p
        self._ext_limit[j] = 0.0
        return (
            force_target
            if force_target is not None
            else Phase.EW_GREEN
            if (rescue or self.restoring)
            else self._target_axis.get(j, opp)
        )

    def _decide(self):
        if self.booting and self.time >= self.config.safety.startup_flash_s:
            self.booting = False
            for j, w in self.watches.items():
                w.booting = False
                w.mmu.restore(self.time)
                self.since[j] = self.time
        if self.mode == "normal_fixed":
            self.camera_ok = True
        else:
            self.poll_camera()
        self.states = {j: self._observe(j) for j in CENTERS}
        if self.mode == "normal_fixed":
            self.receipts = {
                j: c.decide(self.states[j], request=None)
                for j, c in self.coordinator.controllers.items()
            }
        else:
            self.receipts = self.coordinator.step(self.states)

        backup = self._live_backup()
        rescue = self._rescue_active()
        peer_assist = self._peer_assist_active()
        for j in CENTERS:
            w = self.watches[j]
            applied = self._schedule_live_phase(j, backup, rescue)
            if not w.mmu.flashing:
                w.mmu.apply(w._heads(applied), self.time)
                if w.mmu.trip:
                    applied = w.last_phase
            if self.phase[j] != applied:
                self.since[j] = self.time
                self.phase[j] = applied
                w.pedestrian = applied == applied.green and self.pedestrians
            w.last_phase = applied
            w.fallback = backup
            w.peer_assisted = peer_assist
            w.sensor_health = (
                "HEALTHY"
                if self.mode == "normal_fixed"
                else "BACKUP"
                if backup
                else "PEER_ASSISTED"
                if peer_assist
                else "HEALTHY"
            )
            w.extend_until = (
                self.time + LIVE_ALL_RED_STEP_S
                if self.mode == "queuesense_v2"
                and self.phase[j].name.endswith("ALL_RED")
                and not w.mmu.flashing
                else 0.0
            )
            if j in self.receipts:
                self.receipts[j] = self.receipts[j].model_copy(
                    update={
                        "applied_phase": applied,
                        "watchdog_fallback": backup,
                        "sensor_health": w.sensor_health,
                    }
                )

        if self.mode == "queuesense_v2":
            if not self.stopped and any(w.mmu.locked for w in self.watches.values()):
                self.set_stop(True)
            code = None
            if (
                self.stopped
                and not self.flash_logged
                and all(w.mmu.flashing for w in self.watches.values())
            ):
                self.flash_logged = True
                code = "SYSTEM_STOP"
            elif self.restoring and all(
                self.phase[j] == self.phase[j].green for j in self.watches
            ):
                self.restoring = False
                if not any(w.fallback for w in self.watches.values()):
                    code = "SYSTEM_RESTORE"
            if code:
                self.watches["J1"].alert(
                    timestamp_s=self.time,
                    junction_id="Corridor",
                    severity="WARN" if self.stopped else "INFO",
                    fault_code=code,
                    root_cause="System stop" if self.stopped else "Restore requested",
                    auto_fix_action="Clear all approaches",
                    current_safety_mode="FLASHING_AMBER"
                    if self.stopped
                    else self.mode,
                )

            if self.flash_logged and self.restore_pending:
                self.set_stop(False)

    @staticmethod
    def _channel(v, lead, sign, others):
        for dx in (0, 0.1, -0.1, 0.2, -0.2, 0.35, -0.35, 0.5, -0.5):
            offset = 3.55 + sign * dx
            if all(
                abs(offset - w.lateral_offset)
                >= (FLEET[v.kind][1] + FLEET[w.kind][1]) / 2 + 0.09
                for w in others
                if v.s < w.s <= lead.s + lead.half
            ):
                return offset
        return None

    def _lateral(self):
        rescue = next(
            (v for v in self.lanes["west", 0, 0] if v.kind == "ambulance"), None
        )
        wave = self.coordinator.legs["J1", "J2", "west"].start is not None
        for (d, o, i), lane in self.lanes.items():
            if i == 2:
                continue
            inner = self.lanes[d, o, 0]
            middle = self.lanes[d, o, 2]
            obstruction = next((w for w in lane if w.stalled), None) if i else None
            for index in range(len(lane) - 1, -1, -1):
                v = lane[index]
                lead = lane[index - 1] if index else None
                if v.target is None and not (
                    wave
                    or obstruction
                    or (lead and lead.speed < 1 and v.kind in ("auto", "two_wheeler"))
                ):
                    continue
                others = [
                    w for k in range(3) for w in self.lanes[d, o, k] if w is not v
                ]
                if wave and rescue and d == "west" and 0 < v.s - rescue.s < 35:
                    goal = self._safe_offset(v.kind, 2.35 if not i else 5.65)
                    if not self.turning and not any(
                        v.conflicts(w, goal) and abs(w.s - v.s) < v.half + w.half + 1
                        for w in others
                    ):
                        v.lateral_offset += (goal - v.lateral_offset) * DT * 2
                if v.target is None:
                    stops = (-42, 42) if not o else (0,)
                    in_zone = any(0 <= s - STOP - v.s - v.half <= 28 for s in stops)
                    if obstruction and 0 < obstruction.s - v.s <= 35:
                        goal = 1.85
                    elif (
                        in_zone
                        and lead
                        and lead.speed < 1
                        and not wave
                        and v.kind in ("auto", "two_wheeler")
                        and v.turn == "through"
                    ):
                        # Search the shared strip for a width-compatible channel.
                        sign = -1 if i else 1
                        goal = self._channel(v, lead, sign, others)
                        if goal is None:
                            continue
                    else:
                        continue
                    if any(
                        v.conflicts(w, goal)
                        and abs(w.s - v.s)
                        < v.half
                        + w.half
                        + 0.35
                        + max(0, (w.speed - v.speed) if w.s < v.s else 0)
                        for w in others
                    ):
                        continue
                    v.target, v.shift_start, v.progress = (
                        self._safe_offset(v.kind, goal),
                        v.lateral_offset,
                        0,
                    )
                    v.turn = "through"
                dest = inner if v.target < 3 else middle
                span = v.target - v.shift_start
                v.progress = min(1, v.progress + DT * 1.17 / abs(span))
                t = v.progress
                old = v.lateral_offset
                v.lateral_offset = v.shift_start + span * t * t * (3 - 2 * t)
                if any(
                    v.conflicts(w) and abs(v.s - w.s) < v.half + w.half + 0.1
                    for w in others
                ) or any(
                    overlap(straight_pose(v, d, o), curve(*entry)[0])
                    for entry in self.turning
                ):
                    v.lateral_offset = old
                    v.progress = max(0, t - DT * 1.17 / abs(span))
                    continue
                if t == 1:
                    lane.remove(v)
                    dest.append(v)
                    dest.sort(key=lambda w: -w.s)
                    v.target = None

    def _destination(self, d, j, v):
        order = ("west", "south", "east", "north")
        left = v.turn == "left"
        out = order[(order.index(d) + (1 if left else -1)) % 4]
        origin = CENTERS[j] if out in ("north", "south") else 0
        exit_s = (
            STOP + v.half + (0 if origin else CENTERS[j] * (1 if out == "west" else -1))
        )
        return (out, origin, int(left)), exit_s

    def _exit_conflicts(self, key, v):
        d, origin, _ = key
        for i in range(3):
            for w in self.lanes[d, origin, i]:
                if v.conflicts(w):
                    yield w

    def _can_turn(self, d, j, v):
        key, end = self._destination(d, j, v)
        if any(
            other == j and (v.turn == "right" or car.turn == "right" or src == d)
            for car, src, other, _ in self.turning
        ):
            return False
        if v.turn == "right":
            opposite = {
                "west": "east",
                "east": "west",
                "north": "south",
                "south": "north",
            }[d]
            s, cars = self._traffic(j, opposite)
            # Allow enough time to clear the opposing lanes, including startup.
            crossing = (STOP + v.half + 7) / max(3, min(6, v.speed + 2))
            if any(
                w.s - w.half < s + BOX
                and (
                    w.s + w.half > s - STOP
                    or (
                        w.speed > 0.2
                        and s - w.s - w.half
                        < w.speed * crossing + 0.5 * FLEET[w.kind][2] * crossing**2
                    )
                )
                for w in cars
            ):
                return False
        return all(
            abs(w.s - end) > v.half + w.half + 2 + (2 * w.speed if w.s < end else 0)
            for w in self._exit_conflicts(key, v)
        )

    @staticmethod
    def _sweep(v, d, j, t):
        # Reserve the tail swing of long buses as well as the current footprint.
        yield curve(v, d, j, t)[0]
        if v.kind == "bus":
            for index in range(1, 41):
                if t < index / 40:
                    yield curve(v, d, j, index / 40)[0]

    def _advance_turns(self):
        for entry in self.turning.copy():
            v, d, j, t = entry
            _, arc, curvature = curve(v, d, j, t)
            target = min(7, sqrt(2.1 / curvature))
            v.acceleration = max(-3.5, min((target - v.speed) / DT, FLEET[v.kind][2]))
            v.speed += v.acceleration * DT
            t = min(1, t + v.speed * DT / arc)
            proposed = curve(v, d, j, t)[0]
            if any(
                other[0] is not v and overlap(proposed, other)
                for other in self._poses()
            ):
                v.speed = 0
                continue
            entry[3] = t
            if t >= 1:
                key, end = self._destination(d, j, v)
                lane = self.lanes[key]
                if any(
                    abs(w.s - end) < v.half + w.half + 0.5
                    for w in self._exit_conflicts(key, v)
                ):
                    v.speed = 0
                    continue
                self.turning.remove(entry)
                v.s = end
                v.turn = "through"
                lane.append(v)
                lane.sort(key=lambda w: -w.s)

    def _integrate(self, key, occupied):
        d, origin, i = key
        horizontal = not origin
        limit = 97 if horizontal else 55
        lane = self.lanes[key]
        if i != 2:
            self._spawn(key, limit)
        stops = (
            [(0, "J1" if origin < 0 else "J2")] if origin else [(-42, "J1"), (42, "J2")]
        )
        if d == "east":
            stops = [(-42, "J2"), (42, "J1")]
        rear, lead_speed = (
            (EXIT_BLOCK_S, 0)
            if d == "west" and self.scenario == "exit_blocked"
            else (1e6, 0)
        )
        for v in lane.copy():
            _, _, acc, desired, spacing = FLEET[v.kind]
            if self.weather == "rain":
                desired *= 0.82
                acc *= 0.8
            elif self.weather == "dense_fog":
                desired *= 0.55
            front = v.s + v.half
            gap = rear - front
            relative = v.speed - lead_speed
            if any(self.lanes[d, origin, k] for k in range(3) if k != i):
                for k in range(3):
                    if k == i:
                        continue
                    for w in self.lanes[d, origin, k]:
                        distance = w.s - w.half - front
                        if w.s > v.s and distance < gap and v.conflicts(w, v.target):
                            gap, relative = distance, v.speed - w.speed
            if i == 2:
                spacing = 0.5
            if v.target is not None and v.target < 3:
                desired = 4
            if any(
                self.watches[j].mmu.flashing and abs(v.s - s) <= STOP + v.half
                for s, j in stops
            ):
                desired = min(desired, 4)
            turning = False
            for s, j in stops:
                distance = s - STOP - front
                if distance < 0:
                    continue
                phase = self.phase[j]
                green = Phase.EW_GREEN if horizontal else Phase.NS_GREEN
                flashing = self.watches[j].mmu.flashing
                proceed = phase == green
                if phase.green == green and phase.name.endswith("YELLOW"):
                    cycle = (j, self.since[j])
                    if v.amber_decision != cycle:
                        v.amber_decision = cycle
                        v.committed = (
                            self.time - self.since[j] < 1.5
                            and distance < v.speed**2 / 7 + v.speed * 0.5
                            and self.drivers.random() < 0.12
                        )
                    proceed = v.committed
                if flashing:
                    desired = min(desired, sqrt(16 + 4 * distance))
                    proceed = not occupied[j] and not any(
                        entry[2] == j for entry in self.turning
                    )
                blocked = (
                    self.mode == "queuesense_v2"
                    and not self.watches[j].fallback
                    and self.receipts[j].regime == "BLOCKED"
                    and self.receipts[j].gated_phase != green
                    and self.coordinator.controllers[j].modes.get(d, (None,))[0]
                    == "BLOCKED"
                    and v.turn == "through"
                )
                walking = self.watches[j].pedestrian and self.time - self.since[j] < (
                    self.config.safety.pedestrian_walk_s
                    + self.config.safety.pedestrian_clearance_s
                )
                if self.mode == "queuesense_v2" and not self.watches[j].fallback:
                    # Do not commit to a crossing without space for the tail.
                    if (
                        v.turn == "through"
                        and (
                            lead_speed < 2
                            or (self.bus_failed and d == "west" and i == 1)
                        )
                        and rear < s + BOX + 2 * v.half + spacing
                    ):
                        blocked = True
                    if (
                        d == "east"
                        and self.coordinator.legs["J1", "J2", "west"].start is not None
                    ):
                        # Let right turns clear the ambulance lane first.
                        blocked |= any(
                            car.turn == "right"
                            and 0 <= CENTERS[j] - STOP - car.s - car.half < 5
                            for car in self.lanes["west", 0, 0]
                        )
                if v.turn != "through":
                    radius = (
                        STOP
                        + v.half
                        + (-1 if v.turn == "left" else 1) * v.lateral_offset
                    )
                    desired = min(desired, sqrt(min(49, 4.2 * radius) + 4 * distance))
                    if (
                        v.turn == "left"
                        and not flashing
                        and not self.stopped
                        and not self.restoring
                        and j not in self.coordinator.manual
                        and not (self.pedestrians and phase != green)
                    ):
                        proceed = True
                        blocked = False
                    if (
                        proceed
                        and not walking
                        and not blocked
                        and (v.turn == "left" or (not horizontal) not in occupied[j])
                        and self._can_turn(d, j, v)
                    ):
                        if distance <= v.speed * DT + 0.01 and gap > distance:
                            path = list(self._sweep(v, d, j, 0))
                            if not any(
                                other[0] is not v and overlap(pose, other, 0.18)
                                for other in self._poses()
                                for pose in path
                            ):
                                lane.remove(v)
                                self.turning.append([v, d, j, 0.0])
                                self.reserved.extend(path)
                                turning = True
                                break
                        else:
                            break
                    proceed = False
                cross_occupied = (not horizontal) in occupied[j]
                if (not proceed or blocked or cross_occupied) and distance < gap:
                    gap, relative = distance, v.speed
                elif cross_occupied and front <= s - BOX - 0.6:
                    box_dist = s - BOX - 0.6 - front
                    if box_dist < gap:
                        gap, relative = box_dist, v.speed
                break
            if turning:
                continue
            if (
                v.kind == "bus"
                and d == "west"
                and i == 1
                and self.bus_requested
                and not v.stalled
                and -1 <= v.s < 0
                and not self.bus_failed
            ):
                self.bus_failed = v.stalled = True
                self.watches["J1"].alert(
                    timestamp_s=self.time,
                    junction_id="J1",
                    severity="WARN",
                    fault_code="STALLED_VEHICLE",
                    root_cause="Stopped bus on eastbound link",
                    auto_fix_action="Apply lane penalty",
                    current_safety_mode=self.mode,
                )
            dynamic = spacing + max(
                0, v.speed * 1.05 + v.speed * relative / (2 * sqrt(acc * 2.5))
            )
            a = acc * (1 - (v.speed / desired) ** 4 - (dynamic / max(0.1, gap)) ** 2)
            if v.speed < 0.1 and gap <= spacing + 0.25:
                v.reaction = 0.15 + 0.05 * (v.id % 7)
            else:
                v.reaction = max(0, v.reaction - DT)
            before = v.speed
            v.speed = (
                0
                if v.stalled or v.reaction
                else min(max(0, v.speed + max(-6, a) * DT), max(0, gap - 0.25) / DT)
            )
            v.acceleration = (v.speed - before) / DT
            previous = v.s
            v.s += v.speed * DT
            if (
                self.scenario == "exit_blocked"
                and d == "west"
                and v.s + v.half > EXIT_BLOCK_S
            ):
                v.s = EXIT_BLOCK_S - v.half
                v.speed = 0
                v.acceleration = -before / DT
            if self.turning and v.speed:
                pose = straight_pose(v, d, origin)
                if any(overlap(pose, other, 0.18) for other in self.reserved):
                    v.s, v.speed, v.acceleration = previous, 0, -before / DT
            for s, j in stops:
                if (
                    self.watches[j].mmu.flashing
                    and -STOP - v.half < v.s - s < BOX + v.half
                ):
                    occupied[j].add(horizontal)
                if abs(v.s - s) < BOX + v.half:
                    occupied[j].add(horizontal)
                    # Reserve the full vehicle length beyond the far edge at entry.
                    if front <= s - BOX and rear < s + BOX + 2 * v.half + spacing:
                        v.intrusion = j
                    if v.intrusion == j and v.speed < 0.2 and not v.locked:
                        self.locks += 1
                        self.box_locks[j] += 1
                        v.locked = True
                elif v.intrusion == j and v.s - v.half >= s + BOX:
                    v.intrusion = None
                    v.locked = False
            rear, lead_speed = v.s - v.half, v.speed
        while lane and lane[0].s - lane[0].half > limit:
            self.departures.append((self.time, lane.pop(0).wait))
            self.cleared += 1

    def step(self):
        if self.paused:
            return
        if (
            self.bus_requested
            and not self.bus_failed
            and self.scenario != "stalled_bus"
        ):
            self.set_bus(True)
        self._advance_turns()
        self.reserved = [pose for entry in self.turning for pose in self._sweep(*entry)]
        self._lateral()
        occupied = {j: set() for j in CENTERS}
        for v, d, j, _ in self.turning:
            if v.turn == "right":
                occupied[j].add(d in ("west", "east"))
        for j in CENTERS:
            for d in DIRECTIONS:
                s, cars = self._traffic(j, d)
                if any(-STOP - v.half < v.s - s < BOX + v.half for v in cars):
                    occupied[j].add(d in ("east", "west"))
        for key in self.lanes:
            self._integrate(key, occupied)
        # Account once after lane changes and turn transfers have settled.
        for v in self._active_vehicles():
            # Preserve the controller's stationary-obstruction signal, including buses.
            if v.speed < 0.2:
                v.stopped_s += DT
            if v.speed < 0.5 and not v.stalled:
                v.wait += DT
                self.total_wait += DT
        self.tick += 1
        while self.departures and self.departures[0][0] < self.time - 60:
            self.departures.popleft()
        need_transition = any(
            (
                self.phase[j].name.endswith("YELLOW")
                and self.time - self.since[j] >= LIVE_YELLOW_S
            )
            or (
                self.phase[j].name.endswith("ALL_RED")
                and not self.watches[j].mmu.flashing
                and self.time - self.since[j] >= self._ext_limit[j]
            )
            for j in CENTERS
        )
        if self.tick % 10 == 0 or need_transition:
            self._decide()

    def _active_vehicles(self):
        for lane in self.lanes.values():
            yield from lane
        for entry in self.turning:
            yield entry[0]

    def _poses(self):
        for (d, origin, _), lane in self.lanes.items():
            for v in lane:
                yield straight_pose(v, d, origin)
        for entry in self.turning:
            yield curve(*entry)[0]

    def vehicles(self):
        for v, x, z, heading in self._poses():
            yield {
                "id": v.id,
                "kind": v.kind,
                "x": round(x, 3),
                "z": round(z, 3),
                "heading": round(heading, 5),
                "lateral_offset": round(v.lateral_offset, 3),
                "turn": v.turn,
                "blinker": v.blinker,
                "acceleration": round(v.acceleration, 2),
                "speed": round(v.speed, 2),
                "stopped": v.speed < 0.2,
                "stalled": v.stalled,
                "length": 2 * v.half,
                "width": FLEET[v.kind][1],
                "pcu": self.pcu[v.kind],
                "box_lock": v.intrusion if v.locked else None,
            }

    def snapshot(self):
        cars = list(self.vehicles())
        is_smart = self.mode == "queuesense_v2"
        receipts = {
            j: (
                r.model_dump(mode="json")
                if is_smart
                else {
                    **r.model_dump(mode="json"),
                    "regime": "CLEAR",
                    "watchdog_fallback": False,
                    "sensor_health": "HEALTHY",
                    "gate_intervened": False,
                }
            )
            for j, r in self.receipts.items()
        }
        junctions = {}
        for j, state in self.states.items():
            phase = self.phase[j]
            elapsed = max(0.0, self.time - self.since[j])
            is_yellow = phase.name.endswith("YELLOW")
            is_all_red = phase.name.endswith("ALL_RED")
            is_green = phase == phase.green
            amber_cd = {
                arm: (
                    max(1, min(int(LIVE_YELLOW_S), ceil(LIVE_YELLOW_S - elapsed)))
                    if is_yellow and arm in phase.directions
                    else None
                )
                for arm in ("north", "south", "east", "west")
            }
            fixed_cd = (
                None
                if is_smart
                else (
                    max(
                        1,
                        min(int(LIVE_FIXED_GREEN_S), ceil(LIVE_FIXED_GREEN_S - elapsed)),
                    )
                    if is_green
                    else max(1, min(int(LIVE_YELLOW_S), ceil(LIVE_YELLOW_S - elapsed)))
                    if is_yellow
                    else None
                )
            )
            junctions[j] = {
                "x": CENTERS[j],
                "phase": "FLASHING_AMBER"
                if (is_smart and self.watches[j].mmu.flashing)
                else phase,
                "fixed_countdown_s": fixed_cd,
                "amber_countdown_s": amber_cd,
                "clearing_crossing": is_smart
                and is_all_red
                and not self.watches[j].mmu.flashing,
                "intersection_box_occupied": self.box_occupied(j),
                "discharge_veh_s": {
                    d: self.coordinator.discharge.get((j, d)) for d in DIRECTIONS
                },
                "safety_mode": "FIXED_TIMER"
                if not is_smart
                else "FLASHING_AMBER"
                if self.watches[j].mmu.flashing
                else "FIXED_BACKUP"
                if self.watches[j].fallback
                else self.watches[j].sensor_health,
                "elapsed": elapsed,
                "pedestrian": self.watches[j].pedestrian
                and elapsed
                < (
                    self.config.safety.pedestrian_walk_s
                    + self.config.safety.pedestrian_clearance_s
                ),
                "crosswalks": self.watches[j].crosswalks(phase, elapsed),
                "sensor_health": "HEALTHY"
                if not is_smart
                else self.watches[j].sensor_health,
                "mmu_trip": bool(self.watches[j].mmu.trip),
                "manual": (
                    (
                        "ALL_RED"
                        if self.coordinator.manual[j].hold_red
                        else self.coordinator.manual[j].target
                    )
                    if (is_smart and j in self.coordinator.manual)
                    else None
                ),
                "box_lock_count": self.box_locks[j],
                "exit_box_occupancy": {
                    d: o.exit_box_occupancy for d, o in state.downstream.items()
                },
            }
        leg = self.coordinator.priority_leg or ("J1", "J2", "west")
        agent = self.coordinator.legs[leg]
        fallback = is_smart and any(w.fallback for w in self.watches.values())
        wave = (
            is_smart
            and not self.stopped
            and not self.restoring
            and agent.start is not None
            and not fallback
            and not self.coordinator.manual
        )
        stage = "IDLE"
        if wave:
            stage = "CORRIDOR_CLEAR" if agent.released else "FLUSHING_J2"
        elif is_smart and agent.recovery_until and self.time < agent.recovery_until:
            stage = "RECOVERY"
        regime = (
            "CLEAR"
            if not is_smart
            else next(
                name
                for name in ("UNKNOWN", "BLOCKED", "ELEVATED_RISK", "CLEAR")
                if any(r.regime == name for r in self.receipts.values())
            )
        )
        # Current queue plus all trips completed in the last minute.
        waits = [
            v.wait for v in self._active_vehicles() if v.speed < 0.5 and not v.stalled
        ]
        waits.extend(wait for _, wait in self.departures)
        kpis = {
            "avg_wait_s": round(sum(waits) / max(1, len(waits)), 3),
            "cleared_vehicles": self.cleared,
            "box_lock_count": self.locks,
            "active_regime": regime,
            "emergency_stage": stage,
            "watchdog_fallback": fallback,
            "exit_box_occupancy_j1": junctions["J1"]["exit_box_occupancy"]["west"],
            "exit_box_occupancy_j2": junctions["J2"]["exit_box_occupancy"]["west"],
        }
        return {
            "system_stopped": self.stopped if is_smart else False,
            "flashing_amber": (self.flash_logged or self.booting) if is_smart else False,
            "restoring": self.restoring if is_smart else False,
            "time_s": self.time,
            "mode": self.mode,
            "scenario": self.scenario,
            "weather": self.weather,
            "seed": self.seed,
            "paused": self.paused,
            "vehicles": cars,
            "junctions": junctions,
            "safety": {
                **self.config.safety.model_dump(),
                "min_green_s": LIVE_MIN_GREEN_SMART_S,
                "max_green_s": LIVE_MAX_GREEN_SMART_S,
                "fixed_green_s": LIVE_FIXED_GREEN_S,
                "yellow_s": LIVE_YELLOW_S,
                "all_red_s": 0.0,
                "all_red_step_s": LIVE_ALL_RED_STEP_S,
                "max_all_red_extension_s": LIVE_MAX_ALL_RED_EXT_S,
                "max_wait_fairness_s": LIVE_FAIRNESS_MAX_WAIT_S,
            },
            "camera_ok": self.camera_ok if is_smart else True,
            "camera_lost": self.camera_lost,
            "broken_bus": self.bus_requested,
            "stalled_bus": next(
                ({"x": v["x"], "z": v["z"]} for v in cars if v["stalled"]), None
            ),
            "green_wave_active": wave,
            "kpis": kpis,
            "receipts": receipts,
            "run_id": self.incidents.run_id,
            "alerts": self.incidents.current() if is_smart else [],
        }
