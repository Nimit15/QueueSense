import logging
from math import ceil

from queuesense.agents.mmu_guard import SoftwareMMUGuard
from queuesense.core.incidents import CLEARANCE
from queuesense.core.state import CDACTelemetry, Phase
from queuesense.core.topology import JunctionTopology


def fixed_target(state, plan):
    g = state.active_phase.green
    duration = plan.ns_green_s if g == Phase.NS_GREEN else plan.ew_green_s
    return g if state.phase_elapsed_s < duration else g.opposite


class SafetyWatchdogAgent:
    def __init__(self, config):
        self.s = config.safety
        self.extension = 0
        self.extend_until = 0
        self.stop_requested = False
        self.booting = False
        self.live_mmu_managed = False
        self.mmu = self.signal_plan = self.topology = None
        self.incidents = None
        self.isolated = set()
        self.last_phase = self.last_elapsed = None
        self.plan = config.controllers.fixed_time
        self.bad = self.good = self.beat = 0
        self.fallback = self.pedestrian = self.peer_assisted = False
        self.sensor_health = "HEALTHY"

    def countdown(self, phase, elapsed):
        return {
            arm: max(1, ceil(self.s.yellow_s - elapsed))
            if phase.name.endswith("YELLOW") and arm in phase.directions
            else None
            for arm in ("north", "south", "east", "west")
        }

    def crosswalks(self, phase, elapsed):
        duration = self.s.pedestrian_walk_s + self.s.pedestrian_clearance_s
        result = {}
        for arm in ("north", "south", "east", "west"):
            crossing = (
                self.pedestrian
                and phase == phase.green
                and arm in phase.opposite.directions
                and elapsed < duration
            )
            result[arm] = {
                "phase": "WAIT"
                if not crossing
                else "WALK"
                if elapsed < self.s.pedestrian_walk_s
                else "FLASHING_CLEARANCE",
                "waiting": not crossing,
                "crossing": crossing,
                "progress": elapsed / duration if crossing else 0,
                "walk_signal": crossing and elapsed < self.s.pedestrian_walk_s,
            }
        return result

    def alert(self, **fields):
        import sqlite3

        from queuesense.core.incidents import IncidentManager

        try:
            if self.incidents is None:
                self.incidents = IncidentManager()
            return self.incidents.record(**fields)
        except (sqlite3.Error, OSError):
            logging.getLogger(__name__).exception("Blackbox unavailable %s", fields)

    def bind_signals(self, topology, plan):
        """Bind a physical head map once, before the first interval."""
        if self.mmu is not None:
            raise RuntimeError("Cannot replace a running interlock")
        self.topology = topology
        self.signal_plan = {
            phase: {str(i): color.upper() for i, color in enumerate(signal)}
            for phase, signal in plan.items()
        }
        check = SoftwareMMUGuard(topology)
        for phase in Phase:
            if check._check(self.signal_plan[phase], 0):
                raise ValueError(f"Unsafe signal map for {phase}")

    def _heads(self, phase):
        if self.signal_plan is not None:
            return self.signal_plan[phase]
        group, color = phase.value.split("_", 1)
        return self.mmu.indications(
            group, {"GREEN": "G", "YELLOW": "Y", "ALL_RED": "R"}[color]
        )

    def observe_health(self, valid):
        """Count acquisition frames independently of signal actuation."""
        self.good = self.good + 1 if valid else 0
        self.bad = 0 if valid else self.bad + 1

        if self.bad >= self.s.watchdog_strike_limit:
            self.fallback = True
        if self.good >= self.s.watchdog_recovery_frames and not self.isolated:
            self.fallback = False

    def apply(self, state, target, stage=None, *, hold_red=False, manual=False):
        if self.mmu is None:
            self.mmu = SoftwareMMUGuard(
                self.topology or JunctionTopology.preset(junction_id=state.junction_id),
                self.s.yellow_s,
                self.s.all_red_s,
            )
            self.last_phase = state.active_phase
            self.mmu.apply(
                self._heads(self.last_phase), state.sim_time_s - state.phase_elapsed_s
            )
            if self.booting:
                self.mmu.boot()
        s = self.s
        invalid_request = not isinstance(target, Phase) or target != target.green
        raw = target
        valid = state.valid(s) and not invalid_request
        self.beat += 1
        self.observe_health(valid)
        self.sensor_health = (
            "BACKUP"
            if self.fallback
            else "UNKNOWN"
            if not valid
            else "PEER_ASSISTED"
            if self.peer_assisted
            else "HEALTHY"
        )
        reason = None
        if (
            not valid
            and not self.fallback
            and state.active_phase in (Phase.NS_GREEN, Phase.EW_GREEN)
        ):
            target = state.active_phase
        if self.fallback:
            target = fixed_target(state, self.plan)
            stage = None
            manual = False
            # A police all-red lock persists during a sensor fault.
            reason = "fixed-time fallback"
        p = state.active_phase
        g = p.green
        elapsed = state.phase_elapsed_s
        axis = g.name.split("_")[0]
        yellow = Phase(axis + "_YELLOW")
        red = Phase(axis + "_ALL_RED")
        applied = p
        # Reserve clearance before the deadline. Emergency staging may never
        # park a waiting side street at all-red indefinitely.
        due = any(
            state.approaches[d].max_wait_s + s.yellow_s + s.all_red_s + 1
            >= s.max_wait_fairness_s
            for d in Phase.NS_GREEN.directions
        )
        if due and not manual and not hold_red:
            stage = None
            target = Phase.NS_GREEN
        self.stop_requested |= self.mmu.locked
        if self.stop_requested:
            hold_red = True
        if p == yellow:
            self.pedestrian = False
            if elapsed >= s.yellow_s:
                applied = red
            reason = "yellow clearance"
        elif p == red and not self.mmu.flashing:
            reason = (
                "downstream staging" if stage == g.opposite else "all-red clearance"
            )
            if elapsed >= s.all_red_s and state.sim_time_s >= self.extend_until:
                if (
                    state.intersection_box_occupied
                    and elapsed < s.all_red_s + s.max_all_red_extension_s
                    and self.extension < s.max_all_red_extension_s
                ):
                    self.extension += 1
                    self.extend_until = state.sim_time_s + 1
                    reason = CLEARANCE
                    self.alert(
                        timestamp_s=state.sim_time_s,
                        junction_id=state.junction_id,
                        severity="INFO",
                        fault_code="ALL_RED_EXTENDED",
                        root_cause="Vehicle in crossing",
                        auto_fix_action=reason,
                        current_safety_mode="ALL_RED",
                    )
                elif not hold_red and stage != g.opposite:
                    applied = target if manual or due else g.opposite
        elif p == g:
            self.pedestrian |= any(
                state.approaches[d].pedestrian_waiting for d in g.directions
            )
            minimum = max(
                s.min_green_s,
                s.pedestrian_walk_s + s.pedestrian_clearance_s
                if self.pedestrian
                else 0,
            )
            if self.stop_requested and (
                not self.pedestrian
                or elapsed >= s.pedestrian_walk_s + s.pedestrian_clearance_s
            ):
                applied = yellow
            elif elapsed < minimum:
                if target != g:
                    reason = (
                        "pedestrian protection" if self.pedestrian else "minimum green"
                    )
            elif elapsed >= s.max_green_s:
                applied = yellow
                reason = "maximum green"
            elif any(
                state.approaches[d].max_wait_s + s.yellow_s + s.all_red_s + 1
                >= s.max_wait_fairness_s
                for d in g.opposite.directions
            ):
                applied = yellow
                reason = "fairness"
            elif target != g or hold_red:
                applied = yellow
        # Only an accepted indication vector may become a receipt.
        if self.mmu.time == state.sim_time_s and (
            self.last_phase != state.active_phase or self.last_elapsed == elapsed
        ):
            # Repeated reads of the same pre-actuation frame cannot undo clearance.
            applied = self.last_phase
        self.last_elapsed = elapsed
        # A locked interlock owns the output until explicit restoration.
        if self.live_mmu_managed:
            self.last_phase = applied
            mask = int(applied != Phase.NS_GREEN) | (int(applied != Phase.EW_GREEN) << 1)
            telemetry = CDACTelemetry(
                stage_hold=applied == p,
                force_off_mask=mask,
                heartbeat=self.beat,
                interlock_status=applied,
                fallback_active=self.fallback,
            )
            return applied, reason, telemetry
        if self.mmu.flashing:
            applied = red
        elif invalid_request and not self.fallback and not self.stop_requested:
            self.mmu.apply(raw, state.sim_time_s, unauthorized=True)
        else:
            self.mmu.apply(self._heads(applied), state.sim_time_s)
        if (
            self.stop_requested
            and p == red
            and elapsed >= s.all_red_s
            and state.sim_time_s >= self.extend_until
        ):
            self.mmu.flash(state.sim_time_s)
        if self.mmu.trip:
            self.sensor_health = "BACKUP"
            self.fallback = True
            self.good = 0
            applied = self.last_phase
            reason = self.mmu.trip["root_cause"]
            self.alert(**self.mmu.trip)
        if applied != p:
            self.extension = self.extend_until = 0
            self.pedestrian = applied == applied.green and any(
                state.approaches[d].pedestrian_waiting for d in applied.directions
            )
        self.last_phase = applied
        # Bits correspond to inhibited NS and EW vehicle greens respectively.
        mask = int(applied != Phase.NS_GREEN) | (int(applied != Phase.EW_GREEN) << 1)
        telemetry = CDACTelemetry(
            stage_hold=applied == p,
            force_off_mask=mask,
            heartbeat=self.beat,
            interlock_status=applied,
            fallback_active=self.fallback,
        )
        return applied, reason, telemetry
