"""Bundle the verified reports and project estimates for static deployments."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = (
    "benchmark_summary",
    "emergency_flush_summary",
    "stalled_bus_summary",
    "shadow_replay_summary",
    "vision_calibration",
    "passport_sumo_v3",
    "weather_resilience",
)


def main():
    source = ROOT / "results/v2_verified"
    data = {
        key: json.loads((source / f"{key}.json").read_text(encoding="utf8"))
        for key in REPORTS
    }
    data["bom"] = json.loads((ROOT / "configs/bom.json").read_text(encoding="utf8"))
    target = ROOT / "frontend/src/data/verifiedBenchmarks.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf8",
        newline="\n",
    )
    print(f"Synced {len(REPORTS)} reports and BOM to {target}")


if __name__ == "__main__":
    main()
