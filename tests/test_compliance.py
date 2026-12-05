from conftest import PortfolioTestSupport
from hypothesis import assume, given, settings, strategies as st
import numpy as np
from portfolio.agents.compliance import ComplianceAgent, PassiveBreachTracker
from portfolio.agents.manager import PortfolioManager
from portfolio.agents.profiler import ClientProfiler
from portfolio.config import ASSETS, load_rules
from portfolio.models import Client


def test_shared_rule_and_instrument_fixtures(rules, instruments):
    assert len(instruments) == rules["market_model"]["risky_asset_count"] + 1


class TestCompliance(PortfolioTestSupport):
    @settings(max_examples=100, deadline=None, derandomize=True)
    @given(
        equity_a=st.floats(min_value=0.031, max_value=0.1, allow_nan=False, allow_infinity=False),
        equity_b=st.floats(min_value=0.031, max_value=0.1, allow_nan=False, allow_infinity=False),
    )
    def test_hypothesis_never_approves_covariance_volatility_above_cap(self, equity_a, equity_b):
        assume(equity_a + equity_b <= 0.2)
        mandate, _, gate = self.portfolio(1)
        current = {ticker: 0.0 for ticker in ASSETS}
        current["CASH"] = 1.0
        proposal = current.copy()
        proposal.update(A00=equity_a, A01=equity_b)
        proposal["CASH"] = 1.0 - equity_a - equity_b
        gate.covariance_tickers = ("A00", "A01")
        gate.covariance = np.array([[1.0, 0.9], [0.9, 1.0]])
        self.assertGreater(
            gate.risk.estimate_volatility(proposal, gate.covariance_tickers, gate.covariance),
            mandate.max_volatility,
        )
        decision, repaired, _ = gate.decide(current, proposal, mandate)
        self.assertNotEqual(decision, "APPROVE")
        self.assertLessEqual(
            gate.risk.estimate_volatility(repaired, gate.covariance_tickers, gate.covariance),
            mandate.max_volatility + gate.tolerance,
        )

    def test_optimizer_headroom_is_separate_from_hard_limits(self):
        rules = load_rules()
        rules["optimizer_headroom"] = {
            "single_issuer": 0.01,
            "sector": 0.02,
            "asset_class_band": 0.02,
        }
        manager = PortfolioManager(rules)
        self.assertAlmostEqual(manager.issuer_target_cap, rules["single_issuer_cap"] - 0.01)
        self.assertAlmostEqual(manager.sector_target_cap, rules["sector_cap"] - 0.02)
        self.assertAlmostEqual(manager.asset_class_headroom, 0.02)
        self.assertAlmostEqual(rules["single_issuer_cap"], 0.20)

    def test_optimizer_targets_volatility_within_configured_headroom(self):
        mandate, _, _ = self.portfolio(4)
        tickers = tuple(ASSETS[:-1])
        covariance = np.full((len(tickers), len(tickers)), 0.08)
        manager = PortfolioManager(self.rules)
        target = manager.propose(
            mandate,
            {"CASH": 1.0},
            self.instruments,
            {},
            True,
            covariance_tickers=tickers,
            covariance=covariance,
        )
        volatility = manager.risk.estimate_volatility(target, tickers, covariance)
        equity = sum(
            weight
            for ticker, weight in target.items()
            if self.instruments[ticker].asset_class == "Equity"
        )

        self.assertLessEqual(
            volatility,
            self.rules["strategy"]["volatility_target_factor"] * mandate.max_volatility,
        )
        self.assertGreaterEqual(equity, mandate.equity_min + manager.asset_class_headroom)
        self.assertLessEqual(equity, mandate.equity_max - manager.asset_class_headroom)

    @settings(max_examples=100, deadline=None, derandomize=True)
    @given(
        st.lists(
            st.floats(min_value=0, max_value=1, allow_nan=False, allow_infinity=False),
            min_size=len(ASSETS),
            max_size=len(ASSETS),
        )
    )
    def test_hypothesis_compliance_never_approves_invalid_weights(self, values):
        total = sum(values)
        assume(total > 0)
        mandate, current, gate = self.portfolio(4)
        proposal = {ticker: value / total for ticker, value in zip(ASSETS, values)}
        decision, weights, _ = gate.decide(current, proposal, mandate)
        if decision == "APPROVE":
            self.assertEqual(gate.violations(weights, mandate), [])
            turnover = (
                sum(abs(weights.get(s, 0) - current.get(s, 0)) for s in set(weights) | set(current))
                / 2
            )
            self.assertLessEqual(turnover, mandate.client.turnover_cap + 1e-8)

    def test_long_only_and_full_investment_rule(self):
        mandate, weights, gate = self.portfolio()
        weights["A00"] = -0.01
        weights["CASH"] += 0.01
        self.assertIn("long_only_or_fully_invested", gate.violations(weights, mandate))
        weights["A00"] = 0.01
        weights["CASH"] += 0.01
        self.assertIn("long_only_or_fully_invested", gate.violations(weights, mandate))

    def test_liquidity_buffer_rule(self):
        client = Client("cash", 1, liquidity_buffer=0.5, turnover_cap=1)
        mandate, weights, gate = self.portfolio(1, client)
        weights["CASH"] -= 0.02
        weights["A21"] += 0.02
        self.assertIn("liquidity_buffer", gate.violations(weights, mandate))

    def test_equity_band_rule(self):
        client = Client("equity", 3, turnover_cap=1)
        mandate, _, gate = self.portfolio(3, client)
        weights = {s: 0.0 for s in ASSETS}
        weights["CASH"] = 0.05
        for ticker in ASSETS[:21]:
            weights[ticker] = 0.10 / 21
        for ticker in ASSETS[21:-1]:
            weights[ticker] = 0.85 / 13
        self.assertIn("equity_band", gate.violations(weights, mandate))

    def test_max_volatility_rule(self):
        mandate, weights, gate = self.portfolio()
        gate.covariance_tickers = tuple(s for s in ASSETS if s != "CASH")
        gate.covariance = np.eye(len(gate.covariance_tickers))
        self.assertIn("max_volatility", gate.violations(weights, mandate))

    def test_single_issuer_cap_rule(self):
        mandate, _, gate = self.portfolio()
        weights = {s: 0.0 for s in ASSETS}
        weights.update(
            {
                "A00": 0.21,
                "A01": 0.03,
                "A02": 0.03,
                "A03": 0.03,
                "A04": 0.03,
                "A05": 0.03,
                "CASH": 0.05,
            }
        )
        for ticker in ASSETS[21:-1]:
            weights[ticker] = 0.59 / 13
        self.assertIn("single_issuer_cap", gate.violations(weights, mandate))

    def test_sector_cap_rule(self):
        mandate, _, gate = self.portfolio()
        weights = {s: 0.0 for s in ASSETS}
        weights["CASH"] = 0.05
        for ticker in ("A00", "A07", "A14"):
            weights[ticker] = 0.12
        for ticker in ASSETS[:21]:
            if ticker not in ("A00", "A07", "A14"):
                weights[ticker] = 0.14 / 18
        bonds = [s for s in ASSETS[21:-1] if self.instruments[s].sector != "Technology"]
        for ticker in bonds:
            weights[ticker] = 0.45 / len(bonds)
        self.assertIn("sector_cap", gate.violations(weights, mandate))

    def test_restricted_sector_rule(self):
        client = Client("restricted", 3, turnover_cap=1, esg_exclusions=("Technology",))
        mandate = ClientProfiler(self.rules).profile(client)
        eligible_mandate, _, _ = self.portfolio(3)
        weights = PortfolioManager(self.rules).propose(
            eligible_mandate, {"CASH": 1}, self.instruments, {}, False
        )
        gate = ComplianceAgent(self.rules, self.instruments)
        self.assertIn("restricted_sector", gate.violations(weights, mandate))

    def test_credit_floor_rule(self):
        client = Client("credit", 1, turnover_cap=1)
        mandate, weights, gate = self.portfolio(1, client)
        weights["A21"] -= 0.01
        weights["A33"] += 0.01
        self.assertIn("credit_floor", gate.violations(weights, mandate))

    def test_turnover_cap_repairs_or_rejects_large_order(self):
        client = Client("turnover", 3, turnover_cap=0.01)
        mandate, current, gate = self.portfolio(3, client)
        proposal = current.copy()
        proposal["A21"] += 0.02
        proposal["A22"] -= 0.02
        decision, after, reasons = gate.decide(current, proposal, mandate)
        self.assertNotEqual(decision, "APPROVE")
        self.assertIn("turnover_cap", reasons)
        self.assertLessEqual(
            sum(abs(after[s] - current[s]) for s in ASSETS) / 2, mandate.client.turnover_cap + 1e-8
        )

    def test_passive_breach_cures_within_configured_days(self):
        tracker = PassiveBreachTracker(5)
        tracker.scan("a", 10, {"equity_band": 0.1})
        tracker.scan("a", 14, {"equity_band": 0.01})
        tracker.scan("a", 14, {})
        self.assertEqual(tracker.cured, 1)
        self.assertEqual(tracker.uncured, 0)
        self.assertEqual(tracker.overdue, 0)
        self.assertEqual(tracker.max_days_open, 5)
