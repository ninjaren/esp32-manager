import pytest

from esp32_manager.session import Session
from esp32_manager.simulator import SIMULATOR_URL, chip as sim


@pytest.fixture
def session():
    """連到一塊全新的模擬板子。"""
    fresh = sim.SimulatedChip()
    vars(sim.CHIP).update(vars(fresh))
    logs, progress = [], []
    s = Session(logs.append, lambda c, t: progress.append((c, t)))
    s.logs, s.progress = logs, progress
    s.open(SIMULATOR_URL, 115200)
    yield s
    s.close()
