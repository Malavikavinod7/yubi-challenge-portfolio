from __future__ import annotations

import csv
import random
import sys
import unittest
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from portfolio.agents.compliance import ComplianceAgent
from portfolio.agents.manager import PortfolioManager
from portfolio.agents.profiler import ClientProfiler
from portfolio.config import ASSETS, load_rules
from portfolio.market import make_universe
from portfolio.models import Client


class PortfolioTestSupport(unittest.TestCase):
    def setUp(self):
        self.rules = load_rules()
        self.instruments = make_universe(self.rules)

    def portfolio(self, tier: int = 3, client: Client | None = None):
        client = client or Client("test", tier, turnover_cap=1.0)
        mandate = ClientProfiler(self.rules).profile(client)
        weights = PortfolioManager(self.rules).propose(
            mandate, {"CASH": 1.0}, self.instruments, {}, False
        )
        return mandate, weights, ComplianceAgent(self.rules, self.instruments)

    def write_clients(self, directory: str, rows: list[list[object]]) -> str:
        path = Path(directory) / "clients.csv"
        with path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(
                [
                    "client_id",
                    "risk_tier",
                    "horizon_years",
                    "liquidity_buffer",
                    "turnover_cap",
                    "esg_exclusions",
                ]
            )
            writer.writerows(rows)
        return str(path)

    def write_prices(self, directory: str, rows: list[dict[str, float]]) -> str:
        path = Path(directory) / "prices.csv"
        with path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=["date", *ASSETS])
            writer.writeheader()
            for day, row in enumerate(rows):
                writer.writerow({"date": str(day), **row})
        return str(path)


@pytest.fixture(scope="session")
def rules():
    return load_rules()


@pytest.fixture(scope="session")
def instruments(rules):
    return make_universe(rules)


class GarbageOptimizer:
    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)

    def propose(
        self,
        mandate,
        current,
        instruments,
        expected,
        stressed,
        cash_need=0,
        covariance_tickers=(),
        covariance=None,
    ):
        values = [self.rng.random() for _ in ASSETS]
        total = sum(values)
        return dict(zip(ASSETS, [value / total for value in values]))


class ViolatingOptimizer:
    def __init__(self):
        self.calls = 0

    def propose(
        self,
        mandate,
        current,
        instruments,
        expected,
        stressed,
        cash_need=0,
        covariance_tickers=(),
        covariance=None,
    ):
        self.calls += 1
        if self.calls > 1:
            return {**{ticker: 0.0 for ticker in ASSETS}, "CASH": 1.0}
        return {**{ticker: 0.0 for ticker in ASSETS}, "A00": 0.5, "CASH": 0.5}
