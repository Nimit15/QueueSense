from enum import StrEnum
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    NonNegativeFloat,
    NonNegativeInt,
    model_validator,
)

from .config import Fraction

Direction = Literal["north", "south", "east", "west"]
DIRECTIONS = ("north", "south", "east", "west")


class Phase(StrEnum):
    NS_GREEN = "NS_GREEN"
    NS_YELLOW = "NS_YELLOW"
    NS_ALL_RED = "NS_ALL_RED"
    EW_GREEN = "EW_GREEN"
    EW_YELLOW = "EW_YELLOW"
    EW_ALL_RED = "EW_ALL_RED"

    @property
    def green(self):
        return Phase(self.name.split("_")[0] + "_GREEN")

    @property
    def opposite(self):
        return Phase.EW_GREEN if self.green == Phase.NS_GREEN else Phase.NS_GREEN

    @property
    def directions(self):
        return DIRECTIONS[:2] if self.green == Phase.NS_GREEN else DIRECTIONS[2:]


GREENS = (Phase.NS_GREEN, Phase.EW_GREEN)


class Regime(StrEnum):
    CLEAR = "CLEAR"
    ELEVATED_RISK = "ELEVATED_RISK"
    BLOCKED = "BLOCKED"
    UNKNOWN = "UNKNOWN"


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class ApproachState(Record):
    approach: Direction
    queue_pcu: NonNegativeFloat = 0
    upstream_foreground: Fraction | None = None
    platoon_speed: NonNegativeFloat | None = None
    corridor_length: NonNegativeFloat | None = None
    vehicle_count: NonNegativeInt = 0
    mean_wait_s: NonNegativeFloat = 0
    max_wait_s: NonNegativeFloat = 0
    arrival_rate: NonNegativeFloat = 0
    pedestrian_waiting: bool = False
    ambulance_present: bool = False
    ambulance_tracked: bool = False
    ambulance_eta_s: NonNegativeFloat | None = None
    stalled_vehicle: bool = False


class DownstreamObservation(Record):
    link_id: str
    exit_box_occupancy: Fraction | None = None
    link_occupancy: Fraction | None = None
    expected_inflow: NonNegativeFloat = 0
    measured_outflow: NonNegativeFloat = 0
    stalled_lane_fraction: Fraction = 0
    age_s: NonNegativeFloat = 0
    confidence: Fraction = 1
    sensor_ok: bool = True

    def projected_exit(self, seconds):
        net = self.expected_inflow - self.measured_outflow
        return min(1, max(0, self.exit_box_occupancy + seconds * net))

    def is_valid(self, stale_limit_s):
        return bool(
            self.link_id.strip()
            and self.sensor_ok
            and self.confidence > 0
            and self.age_s <= stale_limit_s
            and self.exit_box_occupancy is not None
            and self.link_occupancy is not None
        )


class TrafficState(Record):
    junction_id: str
    sim_time_s: NonNegativeFloat
    approaches: dict[Direction, ApproachState]
    downstream: dict[Direction, DownstreamObservation]
    upstream_link: DownstreamObservation | None = None
    intersection_box_occupied: bool = False
    active_phase: Phase
    phase_elapsed_s: NonNegativeFloat

    @model_validator(mode="after")
    def complete(self):
        if (
            set(self.approaches) != set(DIRECTIONS)
            or self.approaches.keys() != self.downstream.keys()
            or any(k != v.approach for k, v in self.approaches.items())
        ):
            raise ValueError("Four matched approaches required")
        return self

    def valid(self, safety):
        return all(
            x.is_valid(safety.stale_telemetry_s) for x in self.downstream.values()
        )


class PeerMessage(Record):
    from_junction: str
    to_junction: str
    msg_type: Literal[
        "SPILLBACK_WARN",
        "EMERGENCY_FLUSH_REQ",
        "FLUSH_READY",
        "STALLED_LANE_ALERT",
        "GREEN_WAVE_HINT",
    ]
    movement: Direction
    eta_s: NonNegativeFloat | None = None
    severity: Fraction
    timestamp_s: NonNegativeFloat


class CDACTelemetry(Record):
    stage_hold: bool
    force_off_mask: int
    heartbeat: int
    interlock_status: Phase
    fallback_active: bool


class DecisionReceipt(Record):
    timestamp_s: NonNegativeFloat
    junction_id: str
    controller_id: str
    regime: Regime
    ungated_phase: Phase | None
    gated_phase: Phase | None
    applied_phase: Phase
    gate_intervened: bool
    emergency_active: bool
    sensor_health: str = "HEALTHY"
    watchdog_fallback: bool
    safety_override_reason: str | None
    peer_messages: tuple[PeerMessage, ...]
    cdac_telemetry: CDACTelemetry
    human_explanation: str


def advance(state: TrafficState, phase: Phase, dt: float):
    """Feed back one interval of applied signal time for deterministic replay."""
    return state.model_copy(
        update={
            "active_phase": phase,
            "sim_time_s": state.sim_time_s + dt,
            "phase_elapsed_s": (
                state.phase_elapsed_s if phase == state.active_phase else 0
            )
            + dt,
        }
    )
