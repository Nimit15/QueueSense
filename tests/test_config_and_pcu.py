import pytest

from queuesense.agents.vision_agent import VisionAgent
from queuesense.core.config import ExperimentConfig
from queuesense.core.pcu import queue_pcu
from queuesense.core.state import DIRECTIONS, Phase


def test_factors(config):
    assert config.simulation.seeds == list(range(42, 52))
    assert config.simulation.heldout_seeds == [52, 53]
    expected = {
        "two_wheeler": 0.5,
        "three_wheeler": 1.2,
        "bus": 2.2,
        "truck": 2.2,
        "bicycle": 0.4,
        "lcv": 1.5,
        "tempo_traveller": 1.5,
        "mini_bus": 1.5,
        "sedan": 1,
        "suv": 1,
        "muv": 1,
        "hatchback": 1,
        "van": 1,
        "others": 1,
    }
    assert {k: v.default for k, v in config.irc106_pcu.items()} == expected
    assert config.irc106_pcu["lcv"].low == 1.4
    for k, f in expected.items():
        assert queue_pcu({k: 1}, config, adjust=False) == f


def test_composition(config):
    assert queue_pcu({"car": 9, "auto": 1}, config) == 10.2
    assert queue_pcu(
        {"ambulance": 1, "auto": 2, "two_wheeler": 2, "truck": 1, "bus": 1, "car": 5},
        config,
    ) == pytest.approx(6 + 4 + 1.5 + 7.4)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("exit_box_soft_threshold", 0.38),
        ("link_clear_threshold", 0.7),
        ("link_block_threshold", 1.1),
        ("min_green_s", 60),
        ("yellow_s", 2),
        ("all_red_s", 0),
    ],
)
def test_reject(config, key, value):
    data = config.model_dump()
    section = (
        data["controllers"]["selector_v2"]
        if key.endswith("threshold")
        else data["safety"]
    )
    section[key] = value
    with pytest.raises(ValueError):
        ExperimentConfig.model_validate(data)


def test_vision(config):
    counts = {d: ["car", "ambulance"] for d in DIRECTIONS}
    roi = {
        d: {"link_id": d, "link_occupancy": 0, "exit_box_occupancy": 0.1}
        for d in DIRECTIONS
    }
    roi["west"]["link_occupancy"] = float("nan")
    state = VisionAgent(config).observe(
        "J1", 0, Phase.NS_GREEN, 0, counts, roi, {"north": {"stalled_vehicle": True}}
    )
    assert (
        state.approaches["north"].queue_pcu == 2
        and state.approaches["north"].stalled_vehicle
    )
    assert state.approaches["west"].ambulance_present and not state.valid(config.safety)
