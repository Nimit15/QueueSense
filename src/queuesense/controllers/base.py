from abc import ABC, abstractmethod

from queuesense.agents.safety_watchdog import SafetyWatchdogAgent
from queuesense.core.state import GREENS, DecisionReceipt, Regime


def pressure(state, c):
    return {
        g: sum(
            c.alpha * max(a.queue_pcu / c.q_norm, a.upstream_foreground or 0.0)
            + c.beta * a.mean_wait_s / c.w_norm
            + c.gamma * a.arrival_rate / c.a_norm
            for a in (state.approaches[d] for d in g.directions)
        )
        for g in GREENS
    }


def choose(scores, current, margin=0):
    return (
        current.opposite
        if scores[current.opposite] > scores[current] + margin
        else current
    )


class BaseController(ABC):
    def __init__(self, config):
        self.config = config
        self.c = config.controllers
        self.watchdog = SafetyWatchdogAgent(config)

    @abstractmethod
    def propose(self, state, messages=()): ...

    def decide(self, state, *, request=None, messages=()):
        raw, gated, regime = self.propose(state, messages)
        if self.watchdog.isolated or not state.valid(self.config.safety):
            regime = Regime.UNKNOWN
        if (
            request
            and not request.manual
            and not request.emergency
            and regime in (Regime.BLOCKED, Regime.UNKNOWN)
        ):
            request = None
        target = request.target if request else gated
        applied, reason, telemetry = self.watchdog.apply(
            state,
            target,
            request.stage if request else None,
            hold_red=bool(request and request.hold_red),
            manual=bool(request and request.manual),
        )
        if self.watchdog.mmu.trip or raw not in GREENS or gated not in GREENS:
            # Invalid controller values cannot be serialized as Phase fields.
            # The rejected vector is never forwarded to the signal driver.
            regime = Regime.UNKNOWN
            raw = raw if raw in GREENS else None
            gated = gated if gated in GREENS else None
        emergency = bool(request and request.emergency)
        cause = reason or (
            "emergency coordination"
            if emergency
            else "police override"
            if request and request.manual
            else "cross-street recovery"
            if request
            else regime.value.lower().replace("_", " ")
        )
        return DecisionReceipt(
            timestamp_s=state.sim_time_s,
            junction_id=state.junction_id,
            controller_id=self.controller_id,
            regime=regime,
            ungated_phase=raw,
            gated_phase=gated,
            applied_phase=applied,
            gate_intervened=raw != gated,
            emergency_active=emergency,
            sensor_health=self.watchdog.sensor_health,
            watchdog_fallback=telemetry.fallback_active,
            safety_override_reason=reason,
            peer_messages=messages,
            cdac_telemetry=telemetry,
            human_explanation=f"{state.junction_id} applies {applied.value} for {cause}.",
        )
