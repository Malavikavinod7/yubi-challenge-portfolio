import tempfile
from copy import deepcopy

from portfolio.agents.manager import PortfolioManager
from conftest import Client, PortfolioTestSupport
from portfolio.agents.analyst import MarketAnalyst
from portfolio.agents.profiler import ClientProfiler
from portfolio.agents.risk import RiskAgent
from portfolio.config import ASSETS, load_rules
from portfolio.market import generate_market, make_universe
from portfolio.scenarios import apply_scenario
from portfolio.simulation import simulate


class TestStress(PortfolioTestSupport):
    def test_correlation_one_raises_volatility_and_optimizer_reduces_it(self):
        rules = load_rules()
        shock_day = rules["scenario_settings"]["shock_day"]
        window = rules["analytics"]["return_window_days"]
        prices = generate_market(shock_day + window + 2, 172, rules)
        correlated_prices = deepcopy(prices)
        apply_scenario("correlation_one", correlated_prices, rules)
        analyst = MarketAnalyst(rules)
        baseline = analyst.analyze(prices[: shock_day + window + 1])
        correlated = analyst.analyze(correlated_prices[: shock_day + window + 1])

        tickers = correlated[2]
        current = {ticker: 0.9 / len(tickers) for ticker in tickers}
        current["CASH"] = 0.1
        risk = RiskAgent()
        baseline_volatility = risk.estimate_volatility(current, baseline[2], baseline[3])
        correlated_volatility = risk.estimate_volatility(current, tickers, correlated[3])
        self.assertGreater(correlated_volatility, baseline_volatility)
        self.assertTrue(correlated[4])

        instruments = make_universe(rules)
        mandate = ClientProfiler(rules).profile(Client("corr", 5, turnover_cap=1.0))
        manager = PortfolioManager(rules)
        proposal = manager.propose(
            mandate,
            current,
            instruments,
            correlated[0],
            correlated[4],
            covariance_tickers=tickers,
            covariance=correlated[3],
        )
        proposal_volatility = risk.estimate_volatility(proposal, tickers, correlated[3])
        self.assertGreater(correlated_volatility, mandate.max_volatility)
        self.assertLess(proposal_volatility, correlated_volatility)
        self.assertLessEqual(proposal_volatility, mandate.max_volatility)

    def test_perfect_correlation_market_and_zero_volatility_asset(self):
        history = [
            {"A00": 100 * 1.01**day, "A01": 200 * 1.01**day, "A02": 50, "CASH": 1}
            for day in range(30)
        ]
        _, volatility, _, _, _ = MarketAnalyst().analyze(history)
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
