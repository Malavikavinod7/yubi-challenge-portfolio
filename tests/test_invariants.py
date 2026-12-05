import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from portfolio.__main__ import (  # noqa: E402
    ASSETS, AuditLog, Client, ClientProfiler, ComplianceAgent, MarketAnalyst,
    PortfolioManager, load_rules, make_universe,
)


class InvariantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = load_rules()
        cls.universe = make_universe()
        cls.gate = ComplianceAgent(cls.rules, cls.universe)
        cls.mandate = ClientProfiler(cls.rules).profile(Client("property", 4, turnover_cap=1.0))

    def test_random_proposals_never_approve_an_invalid_state(self):
        rng = random.Random(17)
        current = {s: 0.0 for s in ASSETS}
        current["CASH"] = 1.0
        for _ in range(500):
            raw = [rng.random() for _ in ASSETS]
            total = sum(raw)
            proposal = dict(zip(ASSETS, [v / total for v in raw]))
            decision, after, _ = self.gate.decide(current, proposal, self.mandate)
            if decision == "APPROVE":
                self.assertEqual(self.gate.violations(after, self.mandate), [])

    def test_current_feasible_allocation_is_approved_and_conserves_weights(self):
        mandate = ClientProfiler(self.rules).profile(Client("valid", 3, turnover_cap=1))
        target = PortfolioManager().propose(mandate, {"CASH": 1.0}, self.universe, {}, False)
        self.assertAlmostEqual(sum(target.values()), 1)
        self.assertEqual(self.gate.violations(target, mandate), [])
        decision, approved, _ = self.gate.decide(target, target, mandate)
        self.assertEqual(decision, "APPROVE")
        self.assertEqual(approved, target)

    def test_audit_hash_chain_detects_mutation(self):
        log = AuditLog()
        log.append({"kind": "proposal", "weight": 0.25})
        log.append({"kind": "fill", "cents": 100})
        self.assertTrue(log.verify())
        log.rows[0]["weight"] = 0.5
        self.assertFalse(log.verify())

    def test_market_analysis_is_causal(self):
        history = [{"A00": 100 + i, "CASH": 1} for i in range(30)]
        first = MarketAnalyst().analyze(history)
        extended = history + [{"A00": 100000, "CASH": 1}]
        self.assertEqual(first, MarketAnalyst().analyze(extended[:len(history)]))


if __name__ == "__main__":
    unittest.main()
