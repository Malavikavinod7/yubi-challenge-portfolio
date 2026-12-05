from __future__ import annotations

import time

from portfolio.config import ROOT, load_rules
from portfolio.simulation import simulate
from portfolio.verify import verify


def main() -> None:
    rules_path = ROOT / "config" / "rules.yaml"
    defaults = load_rules(rules_path)["run_defaults"]
    results = ROOT / "results"
    for accounts in defaults["scale_accounts"]:
        started = time.perf_counter()
        summary = simulate(defaults["days"], accounts, defaults["seed"], rules_path=rules_path)
        replay = verify(results / "audit.jsonl", results / "summary.json")
        elapsed = time.perf_counter() - started
        if not replay["verified"]:
            raise RuntimeError(f"independent replay failed at {accounts} accounts")
        print(
            f"accounts={accounts} days={summary['days']} simulation={summary['_runtime_seconds']:.2f}s "
            f"pipeline_and_verify={elapsed:.2f}s"
        )


if __name__ == "__main__":
    main()
