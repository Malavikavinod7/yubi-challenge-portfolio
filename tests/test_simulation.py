import json
import tempfile
from pathlib import Path

import numpy as np

from conftest import GarbageOptimizer, PortfolioTestSupport
from portfolio.agents.analyst import MarketAnalyst
from portfolio.simulation import simulate
from portfolio.verify import verify


class TestSimulation(PortfolioTestSupport):
    def test_stress_derisk_is_disabled_by_default(self):
        self.assertFalse(self.rules["strategy"]["stress_de_risk_enabled"])

    def test_analyst_has_no_lookahead(self):
        history = [{"A00": 100 + i, "A01": 200 + 2 * i, "CASH": 1} for i in range(50)]
        future = [{"A00": 100000, "A01": 0.01, "CASH": 1} for _ in range(15)]
        expected = MarketAnalyst().analyze(history[:30])
        changed = history[:30] + future
        actual = MarketAnalyst().analyze(changed[:30])
        self.assertEqual(expected[:3], actual[:3])
        np.testing.assert_array_equal(expected[3], actual[3])
        self.assertEqual(expected[4], actual[4])

    def test_random_optimizer_full_horizon_still_passes_independent_audit(self):
        summary = simulate(504, 5, 105, portfolio_manager=GarbageOptimizer(9))
        audit_path = Path(__file__).resolve().parents[1] / "results" / "audit.jsonl"
        summary_path = audit_path.with_name("summary.json")
        result = verify(audit_path, summary_path)
        self.assertEqual(result["active_breaches"], 0)
        self.assertEqual(result["unsuitable_trades"], 0)
        self.assertEqual(summary["passive_breaches_uncured"], 0)

    def test_summary_json_is_byte_identical_for_same_seed(self):
        simulate(25, 2, 71)
        path = Path(__file__).resolve().parents[1] / "results" / "summary.json"
        first = path.read_bytes()
        simulate(25, 2, 71)
        self.assertEqual(first, path.read_bytes())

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
