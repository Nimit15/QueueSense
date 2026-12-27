from pathlib import Path
from typing import Annotated

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveFloat,
    PositiveInt,
    model_validator,
)

DEFAULT = Path(__file__).resolve().parents[3] / "configs/experiment.yaml"
Fraction = Annotated[float, Field(ge=0, le=1)]
LABELS = {
    "two_wheeler",
    "three_wheeler",
    "hatchback",
    "sedan",
    "suv",
    "muv",
    "van",
    "bicycle",
    "lcv",
    "tempo_traveller",
    "mini_bus",
    "bus",
    "truck",
    "others",
}


class Settings(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, strict=True, frozen=True
    )


class Simulation(Settings):
    network: str
    routes_dir: str
    step_length_s: PositiveFloat
    duration_s: PositiveInt
    warmup_s: int
    seeds: list[int]
    heldout_seeds: list[int]
    receiving_links: dict[str, dict[str, str]]
    wave_offset_s: PositiveFloat


class Factor(Settings):
    low: PositiveFloat
    high: PositiveFloat
    default: PositiveFloat


class Safety(Settings):
    min_green_s: PositiveFloat
    max_green_s: PositiveFloat
    yellow_s: PositiveFloat
    all_red_s: PositiveFloat
    max_all_red_extension_s: float = Field(ge=0, le=3, multiple_of=1)
    startup_flash_s: PositiveFloat
    pedestrian_walk_s: PositiveFloat
    pedestrian_clearance_s: PositiveFloat
    max_wait_fairness_s: PositiveFloat
    stale_telemetry_s: PositiveFloat
    watchdog_strike_limit: PositiveInt
    watchdog_recovery_frames: PositiveInt


class FixedTime(Settings):
    cycle_s: PositiveFloat
    ns_green_s: PositiveFloat
    ew_green_s: PositiveFloat
    yellow_s: PositiveFloat
    all_red_s: PositiveFloat


class Actuated(Settings):
    min_green_s: PositiveFloat
    max_green_s: PositiveFloat
    gap_threshold_s: PositiveFloat


class QueuePressure(Settings):
    alpha: Fraction
    beta: Fraction
    gamma: Fraction
    q_norm: PositiveFloat
    w_norm: PositiveFloat
    a_norm: PositiveFloat


class SelectorV2(Settings):
    lookahead_s: PositiveFloat
    exit_box_clear_threshold: Fraction
    exit_box_soft_threshold: Fraction
    exit_box_block_threshold: Fraction
    link_clear_threshold: Fraction
    link_soft_threshold: Fraction
    link_block_threshold: Fraction
    min_mode_persistence_steps: PositiveInt
    soft_discount_max: Fraction
    stalled_lane_capacity_penalty: Fraction
    switch_hysteresis_margin: Fraction

    def ordered(self):
        return (
            0
            < self.exit_box_clear_threshold
            < self.exit_box_soft_threshold
            < self.exit_box_block_threshold
            <= 1
            and 0
            < self.link_clear_threshold
            < self.link_soft_threshold
            < self.link_block_threshold
            <= 1
        )


class Emergency(Settings):
    discharge_pcu_per_s: PositiveFloat
    flush_lead_time_s: PositiveFloat
    min_clear_exit_occupancy: Fraction
    max_preemption_s: PositiveFloat
    post_recovery_boost_s: PositiveFloat


class Controllers(Settings):
    fixed_time: FixedTime
    actuated: Actuated
    queue_pressure: QueuePressure
    selector_v2: SelectorV2
    emergency: Emergency


class ExperimentConfig(Settings):
    simulation: Simulation
    composition_threshold: Fraction
    irc106_pcu: dict[str, Factor]
    safety: Safety
    controllers: Controllers

    @model_validator(mode="after")
    def validate_plan(self):
        s = self.safety
        f = self.controllers.fixed_time
        a = self.controllers.actuated
        if set(self.irc106_pcu) != LABELS:
            raise ValueError("Incomplete UVH taxonomy")
        if not self.controllers.selector_v2.ordered():
            raise ValueError("Invalid hysteresis")
        if (
            not s.min_green_s < s.max_green_s
            or a.min_green_s >= a.max_green_s
            or s.yellow_s < 5
            or s.all_red_s < 2
        ):
            raise ValueError("Unsafe timing")
        if s.pedestrian_walk_s + s.pedestrian_clearance_s > s.max_green_s:
            raise ValueError("Pedestrian interval exceeds green")
        if (
            (f.yellow_s, f.all_red_s) != (s.yellow_s, s.all_red_s)
            or f.cycle_s != f.ns_green_s + f.ew_green_s + 2 * (f.yellow_s + f.all_red_s)
            or not all(
                s.min_green_s <= g <= s.max_green_s
                for g in (f.ns_green_s, f.ew_green_s)
            )
        ):
            raise ValueError("Inconsistent fallback plan")
        return self


def load_config(path=DEFAULT) -> ExperimentConfig:
    return ExperimentConfig.model_validate(
        yaml.safe_load(Path(path).read_text(encoding="utf8"))
    )
