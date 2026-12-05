from __future__ import annotations

import argparse
import json
import logging
import statistics

from portfolio.config import load_rules
from portfolio.scenarios import SCENARIOS
from portfolio.simulation import simulate


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int)
    parser.add_argument("--accounts", type=int)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--rules", default="config/rules.yaml")
    parser.add_argument("--prices")
    parser.add_argument("--clients")
    parser.add_argument("--scenario", choices=SCENARIOS)
    parser.add_argument("--bench", action="store_true")
    args = parser.parse_args()
    rules = load_rules(args.rules)
    defaults = rules["run_defaults"]
    days = args.days if args.days is not None else defaults["days"]
    accounts = args.accounts if args.accounts is not None else defaults["accounts"]
    seed = args.seed if args.seed is not None else defaults["seed"]
    seeds = range(defaults["benchmark_seeds"]) if args.bench else [seed]
    output = [
        simulate(
            days,
            accounts,
            s,
            args.prices,
            args.clients,
            rules_path=args.rules,
            scenario=args.scenario,
        )
        for s in seeds
    ]
    if args.bench:
        tier_data = {
            t: [next(x for x in r["tiers"] if x["tier"] == t)["sharpe"] for r in output]
            for t in range(1, len(rules["max_volatility_by_tier"]) + 1)
        }
        print(
            json.dumps(
                {
                    "seeds": list(seeds),
                    "mean_sharpe": {k: statistics.fmean(v) for k, v in tier_data.items()},
                    "spread_sharpe": {k: [min(v), max(v)] for k, v in tier_data.items()},
                },
                indent=2,
            )
        )
    else:
        x = output[0]
        logging.info(
            "summary runtime=%.2fs tiers=%s active=%d unsuitable=%d passive_opened=%d passive_cured=%d passive_max_days=%d passive_uncured=%d",
            x["_runtime_seconds"],
            ",".join(f"{row['tier']}:{row['sharpe']:.2f}" for row in x["tiers"]),
            x["active_breaches"],
            x["unsuitable_trades"],
            x["passive_breaches_opened"],
            x["passive_breaches_cured"],
            x["passive_breaches_max_days_open"],
            x["passive_breaches_uncured"],
        )
