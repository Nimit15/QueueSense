"""Recovery is time from entering art_east_out until both streets have seen NS green."""

from queuesense.simulation.incidents import experiment

if __name__ == "__main__":
    experiment(
        "emergency_flush_summary",
        {
            "no_preemption": ("A", "ev_normal"),
            "naive_local_preemption": ("A", "ev_local"),
            "queuesense_downstream_flush": ("A", "ev_flush"),
        },
        "bottleneck",
        [
            "ambulance_travel_time_s",
            "ambulance_wait_s",
            "entry_to_J2_exit_s",
            "green_interruptions",
            "ambulance_stops",
            "cross_street_recovery_delay_s",
            "safety_violations",
            "flush_request_s",
            "recovery_boost_s",
            "J2_green_lead_s",
        ],
    )
