import math

import numpy as np

from conftest import PortfolioTestSupport
from portfolio.agents.execution import ExecutionAgent
from portfolio.agents.risk import RiskAgent
from portfolio.ledger import performance_metrics


class TestAccounting(PortfolioTestSupport):
    def test_correlated_portfolio_volatility_matches_two_asset_covariance(self):
        weights = {"A": 0.5, "B": 0.5}
        covariance = np.array([[0.04, 0.03], [0.03, 0.09]])
        volatility = RiskAgent().estimate_volatility(weights, ("A", "B"), covariance)
        diagonal_estimate = math.sqrt(0.5**2 * 0.04 + 0.5**2 * 0.09)

        self.assertAlmostEqual(volatility, math.sqrt(0.0475))
        self.assertGreater(volatility, diagonal_estimate)

    def test_risk_agent_reports_current_drawdown_after_partial_recovery(self):
        self.assertAlmostEqual(RiskAgent().current_drawdown([100.0, 80.0, 90.0]), 0.1)

    def test_sharpe_uses_daily_excess_return_over_cash(self):
        prices = [{"CASH": 1.0}, {"CASH": 1.0}, {"CASH": 1.0}]
        metrics = performance_metrics([100.0, 101.0, 102.01], 100.0, prices)
        self.assertGreater(metrics["sharpe"], 0)
        self.assertAlmostEqual(metrics["annualized_return"], (1.0201 ** (252 / 3)) - 1)

    def test_withdrawal_is_not_mistaken_for_an_investment_loss(self):
        prices = [{"CASH": 1.0}, {"CASH": 1.0}]
        metrics = performance_metrics([100.0, 80.0], 100.0, prices, external_flows={1: 20.0})
        self.assertAlmostEqual(metrics["annualized_return"], 0.0)
        self.assertAlmostEqual(metrics["volatility"], 0.0)

    def test_execution_cent_accounting_and_withdrawal_larger_than_cash(self):
        mandate, target, _ = self.portfolio(3)
        holdings, costs, _ = ExecutionAgent().fill(
            10_000_000, {"CASH": 1.0}, target, {}, self.instruments, self.rules
        )
        self.assertEqual(sum(holdings.values()), 10_000_000 - costs)
        withdrawn = ExecutionAgent().process_withdrawal(holdings, holdings["CASH"] + 100_000)
        self.assertGreaterEqual(withdrawn["CASH"], 0)
        self.assertEqual(
            sum(withdrawn.values()), sum(holdings.values()) - holdings["CASH"] - 100_000
        )
        self.assertTrue(all(value >= 0 for value in withdrawn.values()))
