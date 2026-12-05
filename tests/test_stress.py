import tempfile

from conftest import PortfolioTestSupport
from portfolio.agents.analyst import MarketAnalyst
from portfolio.config import ASSETS
from portfolio.market import generate_market
from portfolio.simulation import simulate


class TestStress(PortfolioTestSupport):
    def test_perfect_correlation_market_and_zero_volatility_asset(self):
        history = [
            {"A00": 100 * 1.01**day, "A01": 200 * 1.01**day, "A02": 50, "CASH": 1}
            for day in range(30)
        ]
        _, volatility, _ = MarketAnalyst().analyze(history)
        self.assertAlmostEqual(volatility["A00"], volatility["A01"])
        self.assertEqual(volatility["A02"], 0)

    def test_crash_and_price_to_zero_scenarios_complete(self):
        rows = generate_market(18, 11)
        for row in rows[7:]:
            for ticker in ASSETS[:-1]:
                if ticker != "A00":
                    row[ticker] *= 0.6
            row["A00"] = 0.0
        with tempfile.TemporaryDirectory() as directory:
            prices = self.write_prices(directory, rows)
            clients = self.write_clients(directory, [["crash", 3, 10, 0.05, 0.6, ""]])
            summary = simulate(18, 1, 11, prices, clients)
            self.assertEqual(summary["passive_breaches_uncured"], 0)
            self.assertGreaterEqual(summary["clients"][0]["final_nav_cents"], 0)
