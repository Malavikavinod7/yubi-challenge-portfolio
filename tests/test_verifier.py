import tempfile
from pathlib import Path
from unittest.mock import patch

from conftest import PortfolioTestSupport, ViolatingOptimizer
from portfolio.agents.compliance import ComplianceAgent
from portfolio.market import load_prices
from portfolio.simulation import simulate
from portfolio.verify import VerificationError, verify


class TestVerifier(PortfolioTestSupport):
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

    def test_nan_prices_are_rejected_at_load_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.csv"
            path.write_text("date,A00\n0,nan\n")
            with self.assertRaises(ValueError):
                load_prices(str(path))
