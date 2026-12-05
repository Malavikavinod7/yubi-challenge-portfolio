import json
import tempfile
from pathlib import Path

from conftest import PortfolioTestSupport
from portfolio.audit import AuditLog
from portfolio.simulation import simulate
from portfolio.verify import VerificationError, verify


class TestAudit(PortfolioTestSupport):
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

    def test_hash_chain_detects_change(self):
        log = AuditLog()
        log.append({"kind": "proposal", "weight": 0.25})
        log.append({"kind": "fill", "cents": 100})
        self.assertTrue(log.verify())
        log.rows[0]["weight"] = 0.5
        self.assertFalse(log.verify())
