from collections import Counter

from .config import ExperimentConfig

ALIASES = {"auto": "three_wheeler", "car": "sedan", "ambulance": "van"}
GROUPS = (("two_wheeler",), ("three_wheeler",), ("bus", "truck"))


def queue_pcu(
    counts: dict[str, int], config: ExperimentConfig, *, adjust=True
) -> float:
    vehicles = Counter()
    for label, n in counts.items():
        key = ALIASES.get(label, label)
        if key not in config.irc106_pcu or type(n) is not int or n < 0:
            raise ValueError("Invalid vehicle count")
        vehicles[key] += n
    high = {
        k
        for group in GROUPS
        if adjust
        and sum(vehicles[x] for x in group)
        > vehicles.total() * config.composition_threshold
        for k in group
    }
    return sum(
        n * (config.irc106_pcu[k].high if k in high else config.irc106_pcu[k].default)
        for k, n in vehicles.items()
    )
