from __future__ import annotations


from portfolio.config import ROOT, load_rules
from portfolio.simulation import simulate
from portfolio.scenarios import SCENARIOS
from portfolio.verify import verify


def main() -> None:
    rules_path = ROOT / "config" / "rules.yaml"
    rules = load_rules(rules_path)
    defaults = rules["run_defaults"]
    results = ROOT / "results"
    for scenario in SCENARIOS:
        summary = simulate(
            defaults["days"],
            defaults["accounts"],
            defaults["seed"],
            rules_path=rules_path,
            scenario=scenario,
        )
        replay = verify(results / "audit.jsonl", results / "summary.json")
        counts = (
            summary["active_breaches"],
            summary["unsuitable_trades"],
            summary["passive_breaches_uncured"],
        )
        if counts != (0, 0, 0) or not replay["verified"]:
            raise RuntimeError(f"{scenario} failed safety checks: {counts}; replay={replay}")
        print(
            f"{scenario}: active={counts[0]} unsuitable={counts[1]} uncured_passive={counts[2]} verifier=verified"
        )


if __name__ == "__main__":
    main()
