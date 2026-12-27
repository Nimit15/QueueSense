from pathlib import Path

import yaml


def test_import():
    import queuesense

    assert queuesense.__name__ == "queuesense"


def test_config():
    path = Path(__file__).resolve().parents[1] / "configs" / "experiment.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    for key in ("irc106_pcu", "controllers", "safety", "simulation"):
        assert isinstance(config[key], dict)
