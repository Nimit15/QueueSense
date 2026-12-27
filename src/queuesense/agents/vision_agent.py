from collections import Counter

from queuesense.core.pcu import queue_pcu
from queuesense.core.state import (
    DIRECTIONS,
    ApproachState,
    DownstreamObservation,
    TrafficState,
)


class VisionAgent:
    def __init__(self, config):
        self.config = config

    def camera_state(self, state, direction, result):
        """Merge a supervised ROI into the junction frame before corridor.step."""
        obs = state.downstream[direction]
        arm = state.approaches[direction]
        if result["state"] == "UNKNOWN":
            obs = obs.model_copy(update={"exit_box_occupancy": None})
        else:
            obs = obs.model_copy(update={"exit_box_occupancy": result["occupancy"]})
            arm = arm.model_copy(
                update={
                    "queue_pcu": result["queue_pcu"],
                    "upstream_foreground": result["upstream_foreground"],
                    "stalled_vehicle": result["stalled"],
                }
            )
        return state.model_copy(
            update={
                "downstream": {**state.downstream, direction: obs},
                "approaches": {**state.approaches, direction: arm},
            }
        )

    def observe(
        self,
        junction_id,
        sim_time_s,
        active_phase,
        phase_elapsed_s,
        counts,
        roi,
        metrics=None,
    ):
        """Accept per-direction counts or sequences of classified detection labels."""
        approaches = {}
        downstream = {}
        for d in DIRECTIONS:
            stats = dict((metrics or {}).get(d, {}))
            try:
                raw = counts[d]
                vehicles = raw if isinstance(raw, dict) else Counter(raw)
                pcu = queue_pcu(vehicles, self.config)
                stats.setdefault("ambulance_present", bool(vehicles.get("ambulance")))
                approaches[d] = ApproachState(
                    approach=d,
                    queue_pcu=pcu,
                    vehicle_count=sum(vehicles.values()),
                    **stats,
                )
                downstream[d] = DownstreamObservation.model_validate(
                    roi[d], strict=True
                )
            except (KeyError, ValueError, TypeError):
                approaches.setdefault(d, ApproachState(approach=d))
                downstream[d] = DownstreamObservation(link_id="", sensor_ok=False)
        return TrafficState(
            junction_id=junction_id,
            sim_time_s=sim_time_s,
            active_phase=active_phase,
            phase_elapsed_s=phase_elapsed_s,
            approaches=approaches,
            downstream=downstream,
        )
