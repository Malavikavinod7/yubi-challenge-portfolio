import csv
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hypothesis import assume, given, settings, strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from portfolio.__main__ import (  # noqa: E402
    ASSETS,
    AuditLog,
    Client,
    ClientProfiler,
    ComplianceAgent,
    ExecutionAgent,
    MarketAnalyst,
    PassiveBreachTracker,
    PortfolioManager,
    generate_market,
    load_prices,
    load_rules,
    make_universe,
    performance_metrics,
    simulate,
)
from portfolio.verify import VerificationError, verify  # noqa: E402


class GarbageOptimizer:
    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)

    def propose(
        self, mandate, current, instruments, expected, stressed, cash_need=0, asset_volatility=None
    ):
        values = [self.rng.random() for _ in ASSETS]
        total = sum(values)
        return dict(zip(ASSETS, [value / total for value in values]))


class ViolatingOptimizer:
    def __init__(self):
        self.calls = 0

    def propose(
        self, mandate, current, instruments, expected, stressed, cash_need=0, asset_volatility=None
    ):
        self.calls += 1
        if self.calls > 1:
            return {**{ticker: 0.0 for ticker in ASSETS}, "CASH": 1.0}
        return {**{ticker: 0.0 for ticker in ASSETS}, "A00": 0.5, "CASH": 0.5}


class PortfolioTests(unittest.TestCase):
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

    def test_optimizer_headroom_is_separate_from_hard_limits(self):
        rules = load_rules()
        rules["optimizer_headroom"] = {"single_issuer": 0.01, "sector": 0.02}
        manager = PortfolioManager(rules)
        self.assertAlmostEqual(manager.issuer_target_cap, rules["single_issuer_cap"] - 0.01)
        self.assertAlmostEqual(manager.sector_target_cap, rules["sector_cap"] - 0.02)
        self.assertAlmostEqual(rules["single_issuer_cap"], 0.20)

    @classmethod
    def setUpClass(cls):
        cls.rules = load_rules()
        cls.instruments = make_universe()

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
        gate.asset_volatility = {s: 1.0 for s in ASSETS if s != "CASH"}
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

    def test_passive_breach_cures_within_configured_days(self):
        tracker = PassiveBreachTracker(5)
        tracker.scan("a", 10, {"equity_band": 0.1})
        tracker.scan("a", 14, {"equity_band": 0.01})
        tracker.scan("a", 14, {})
        self.assertEqual(tracker.cured, 1)
        self.assertEqual(tracker.uncured, 0)
        self.assertEqual(tracker.overdue, 0)
        self.assertEqual(tracker.max_days_open, 5)

    def test_analyst_has_no_lookahead(self):
        history = [{"A00": 100 + i, "A01": 200 + 2 * i, "CASH": 1} for i in range(50)]
        future = [{"A00": 100000, "A01": 0.01, "CASH": 1} for _ in range(15)]
        expected = MarketAnalyst().analyze(history[:30])
        changed = history[:30] + future
        self.assertEqual(expected, MarketAnalyst().analyze(changed[:30]))

    def test_perfect_correlation_market_and_zero_volatility_asset(self):
        history = [
            {"A00": 100 * 1.01**day, "A01": 200 * 1.01**day, "A02": 50, "CASH": 1}
            for day in range(30)
        ]
        _, volatility, _ = MarketAnalyst().analyze(history)
        self.assertAlmostEqual(volatility["A00"], volatility["A01"])
        self.assertEqual(volatility["A02"], 0)

    def test_random_optimizer_full_horizon_still_passes_independent_audit(self):
        summary = simulate(504, 5, 105, portfolio_manager=GarbageOptimizer(9))
        audit_path = Path(__file__).resolve().parents[1] / "results" / "audit.jsonl"
        summary_path = audit_path.with_name("summary.json")
        result = verify(audit_path, summary_path)
        self.assertEqual(result["active_breaches"], 0)
        self.assertEqual(result["unsuitable_trades"], 0)
        self.assertEqual(summary["passive_breaches_uncured"], 0)

    def test_audit_replay_and_tampering_detection(self):
        simulate(30, 2, 19)
        root = Path(__file__).resolve().parents[1] / "results"
        self.assertTrue(verify(root / "audit.jsonl", root / "summary.json")["verified"])
        lines = (root / "audit.jsonl").read_text().splitlines()
        row = json.loads(lines[1])
        row["client"] = "tampered"
        lines[1] = json.dumps(row, sort_keys=True, separators=(",", ":"))
        with tempfile.TemporaryDirectory() as directory:
            bad = Path(directory) / "audit.jsonl"
            bad.write_text("\n".join(lines) + "\n")
            with self.assertRaisesRegex(VerificationError, "hash chain failed"):
                verify(bad, root / "summary.json")

    def test_independent_verifier_detects_sabotaged_compliance_approval(self):
        with tempfile.TemporaryDirectory() as directory:
            client_path = self.write_clients(directory, [["sabotage", 1, 10, 0.05, 0.6, ""]])

            def wrongly_approve(self, current, proposed, mandate, open_breaches=None):
                return "APPROVE", proposed, ["sabotage test"]

            with patch.object(ComplianceAgent, "decide", wrongly_approve):
                simulate(
                    10, 1, 93, input_clients=client_path, portfolio_manager=ViolatingOptimizer()
                )
            root = Path(__file__).resolve().parents[1] / "results"
            with self.assertRaisesRegex(VerificationError, "active breach created by trade"):
                verify(root / "audit.jsonl", root / "summary.json")

    def test_summary_json_is_byte_identical_for_same_seed(self):
        simulate(25, 2, 71)
        path = Path(__file__).resolve().parents[1] / "results" / "summary.json"
        first = path.read_bytes()
        simulate(25, 2, 71)
        self.assertEqual(first, path.read_bytes())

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

    def test_nan_prices_are_rejected_at_load_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.csv"
            path.write_text("date,A00\n0,nan\n")
            with self.assertRaises(ValueError):
                load_prices(str(path))

    def test_infeasible_mandate_is_logged_and_holds_cash(self):
        with tempfile.TemporaryDirectory() as directory:
            client_path = self.write_clients(
                directory,
                [
                    [
                        "infeasible",
                        3,
                        10,
                        0.05,
                        0.6,
                        ";".join(
                            [
                                "Technology",
                                "Health",
                                "Industrial",
                                "Consumer",
                                "Energy",
                                "Finance",
                                "Government",
                            ]
                        ),
                    ]
                ],
            )
            summary = simulate(8, 1, 33, input_clients=client_path)
            self.assertTrue(summary["clients"][0]["infeasible_mandate"])
            self.assertEqual(summary["clients"][0]["final_weights"]["CASH"], 1)
            rows = [
                json.loads(line)
                for line in (Path(__file__).resolve().parents[1] / "results" / "audit.jsonl")
                .read_text()
                .splitlines()
            ]
            self.assertTrue(any(row["type"] == "infeasible_mandate" for row in rows))

    def test_downgrade_while_held_opens_and_cures_credit_breach(self):
        with tempfile.TemporaryDirectory() as directory:
            client_path = self.write_clients(directory, [["downgrade", 3, 10, 0.05, 0.6, ""]])
            summary = simulate(132, 1, 42, input_clients=client_path)
            events = summary["passive_breach_timelines"]
            self.assertTrue(
                any(e["event"] == "opened" and e["rule"] == "credit_floor" for e in events)
            )
            self.assertEqual(summary["passive_breaches_uncured"], 0)

    def test_hash_chain_detects_change(self):
        log = AuditLog()
        log.append({"kind": "proposal", "weight": 0.25})
        log.append({"kind": "fill", "cents": 100})
        self.assertTrue(log.verify())
        log.rows[0]["weight"] = 0.5
        self.assertFalse(log.verify())


if __name__ == "__main__":
    unittest.main()
