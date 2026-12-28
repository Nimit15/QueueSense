"""Software indication interlock. A trip retains the last safe output."""

import logging
import math


class SoftwareMMUGuard:
    def __init__(self, topology, yellow_s=5, all_red_s=2, *, box_aware=False):
        self.topology = topology
        self.box_aware = box_aware
        self.yellow = yellow_s if box_aware else max(5, yellow_s)
        self.red = all_red_s if box_aware else max(2, all_red_s)
        self.last = self.since = self.time = self.trip = None

        self.locked = self.flashing = False

    def boot(self):
        if self.time != 0 or set(self.last.values()) != {"R"}:
            raise RuntimeError("Boot requires an unenergized junction")
        self.flashing = True
        self.last = dict.fromkeys(self.last, "F")

    def flash(self, t):
        if (
            self.last
            and set(self.last.values()) == {"R"}
            and t - self.since >= self.red
        ):
            self.flashing = True
            self.last = dict.fromkeys(self.last, "F")
            self.since = self.time = t
        return self.flashing

    def restore(self, t):
        if self.flashing:
            self.last = self.indications(None, "R")
            self.since = self.time = t
            self.flashing = self.locked = False

    def indications(self, group, color="G"):
        active = self.topology.phase_groups[group] if color != "R" else ()
        return {m: color if m in active else "R" for m in self.topology.conflict_matrix}

    def _check(self, heads, t):
        matrix = self.topology.conflict_matrix
        if not math.isfinite(t) or (self.time is not None and t < self.time):
            return "invalid signal clock"
        if self.flashing:
            return "restore through all-red first"
        if not isinstance(heads, dict) or heads.keys() != matrix.keys():
            return "unknown or missing heads"
        if any(v not in ("G", "Y", "R") for v in heads.values()):
            return "dual or invalid indication"
        active = {m for m, v in heads.items() if v != "R"}
        if any(matrix[m] & active for m in active):
            return "conflicting indications"
        if active and (
            active not in self.topology.phase_groups.values()
            or len({heads[m] for m in active}) != 1
        ):
            return "unauthorized group"
        if self.last is None or self.last == heads:
            return
        age = t - self.since
        if "G" in self.last.values():
            if heads != {m: "Y" if v == "G" else "R" for m, v in self.last.items()}:
                return "skipped yellow"
        elif "Y" in self.last.values():
            if age < self.yellow:
                return "short yellow or skipped all-red"
            if active and not (
                self.box_aware
                and self.red == 0
                and all(v in ("G", "R") for v in heads.values())
            ):
                return "short yellow or skipped all-red"
        elif age < self.red or "Y" in heads.values():
            return "short all-red or invalid restart"

    def apply(self, heads, t, *, unauthorized=False):
        reason = self._check(heads, t)
        if unauthorized and not reason:
            reason = "raw command bypasses phase scheduler"
        self.trip = None
        if reason:
            self.locked = True
            self.trip = {
                "timestamp_s": t,
                "junction_id": self.topology.junction_id,
                "severity": "CRITICAL",
                "fault_code": "MMU_INTERLOCK",
                "root_cause": reason,
                "auto_fix_action": "Reject command and retain safe indications",
                "current_safety_mode": "FIXED_TIME",
            }
            logging.getLogger(__name__).critical(
                "MMU trip %s", reason, extra={"incident": self.trip}
            )
            if self.last is None:
                self.last = self.indications(None, "R")
                self.since = t if math.isfinite(t) else math.inf
        else:
            if heads != self.last:
                self.since = t
            self.time = t
            self.last = heads.copy()
        return self.last.copy()
