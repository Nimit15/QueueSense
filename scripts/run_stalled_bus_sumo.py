from queuesense.simulation.incidents import experiment

if __name__ == "__main__":
    experiment(
        "stalled_bus_summary",
        {
            "normal_fixed": ("A", "bus"),
            "blind_pressure_C": ("C", "bus"),
            "queuesense_v2": ("S", "bus"),
        },
        "uneven",
        ["mean_wait_s", "box_lock_steps", "corridor_throughput_veh", "stopped_s"],
    )
