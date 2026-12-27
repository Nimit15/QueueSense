import pytest

from queuesense.core.config import load_config


@pytest.fixture
def config():
    return load_config()
