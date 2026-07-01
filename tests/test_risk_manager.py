import os
import tempfile

import pytest

from src import risk_manager
from src.state import State


@pytest.fixture
def state():
    with tempfile.TemporaryDirectory() as d:
        yield State(os.path.join(d, "state.json"))


def test_reserve_blocks_over_daily_cap(state, monkeypatch):
    monkeypatch.setattr(risk_manager.CONFIG, "max_daily_usd", 100.0)
    monkeypatch.setattr(risk_manager.CONFIG, "max_trade_usd", 100.0)

    risk_manager.reserve(state, 60)
    risk_manager.reserve(state, 40)
    assert state.daily_spend_usd() == 100

    with pytest.raises(risk_manager.RiskLimitExceeded):
        risk_manager.reserve(state, 1)


def test_reserve_blocks_over_per_trade_cap(state, monkeypatch):
    monkeypatch.setattr(risk_manager.CONFIG, "max_daily_usd", 1000.0)
    monkeypatch.setattr(risk_manager.CONFIG, "max_trade_usd", 25.0)

    with pytest.raises(risk_manager.RiskLimitExceeded):
        risk_manager.reserve(state, 26)


def test_sized_trade_usd_respects_remaining_daily_budget(state, monkeypatch):
    monkeypatch.setattr(risk_manager.CONFIG, "max_daily_usd", 100.0)
    monkeypatch.setattr(risk_manager.CONFIG, "max_trade_usd", 25.0)

    state.add_spend(90)
    assert risk_manager.sized_trade_usd(state) == pytest.approx(10.0)
