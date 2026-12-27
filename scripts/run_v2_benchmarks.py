import json
import os
from concurrent.futures import ProcessPoolExecutor
from statistics import fmean, pstdev

from queuesense.core.config import load_config
from queuesense.simulation.sumo_runner import CONTROLLERS, RAW, SCENARIOS, run, save


def aggregate(rows):
    metrics = {
        k: fmean(x[k] for x in rows) for k in rows[0] if k != "regime_distribution"
    }
    metrics["regime_distribution"] = {
        k: fmean(x["regime_distribution"][k] for x in rows)
        for k in rows[0]["regime_distribution"]
    }
    return metrics


def summary(data, seeds):
    result = {}
    for label in (*SCENARIOS, "overall"):
        scenarios = SCENARIOS if label == "overall" else [label]
        table = result[label] = {}
        for key in CONTROLLERS:
            pairs = [(s, n) for s in scenarios for n in seeds]
            trials = [data[s, n, key] for s, n in pairs]
            row = (
                aggregate(trials)
                if label != "overall"
                else aggregate([result[s][key] for s in scenarios])
            )
            row["std_wait_s"] = pstdev(
                fmean(data[s, n, key]["mean_wait_s"] for s in scenarios) for n in seeds
            )
            for metric in (
                "mean_wait_s",
                "p95_wait_s",
                "throughput_veh",
                "box_lock_steps",
                "max_continuous_spillback_s",
            ):
                row["paired_S_minus_baseline_" + metric] = fmean(
                    data[s, n, "S"][metric] - data[s, n, key][metric] for s, n in pairs
                )
            assert row["mean_wait_s"] >= 0
            table[key] = row
        assert len(table) == 6
    for key, row in result["overall"].items():
        assert row["mean_wait_s"] == fmean(
            result[s][key]["mean_wait_s"] for s in SCENARIOS
        )
    return result


def task(args):
    row = run(*args)
    (RAW / ("_".join(map(str, args)) + ".json")).write_text(json.dumps(row))
    return row


if __name__ == "__main__":
    cfg = load_config().simulation
    report = {
        "sign": "S - baseline; negative wait delta = faster / better",
        "window": "SUMO waitingTime for vehicles departed after warmup including unfinished, throughput counts arrivals after warmup. Population std across seeds. Lock counts are junction-seconds. Regimes are controller receipts.",
        "duration_s": cfg.duration_s,
        "warmup_s": cfg.warmup_s,
    }
    with ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as pool:
        for split, seeds in [("training", cfg.seeds), ("heldout", cfg.heldout_seeds)]:
            jobs = [(s, n, k) for n in seeds for s in SCENARIOS for k in CONTROLLERS]
            data = {}
            for args, row in zip(jobs, pool.map(task, jobs)):
                data[args] = row
                print(
                    args,
                    round(row["mean_wait_s"], 2),
                    row["box_lock_steps"],
                    row["max_continuous_spillback_s"],
                    flush=True,
                )
            report[split] = dict(seeds=seeds, **summary(data, seeds))
    save("benchmark_summary", report)
