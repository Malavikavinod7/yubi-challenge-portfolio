from __future__ import annotations

import argparse
import json
import logging
import statistics
import tempfile
from pathlib import Path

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
    active_rules_path = args.rules
    no_derisk_path = None
    benchmark_directory = None
    if args.bench:
        benchmark_directory = tempfile.TemporaryDirectory()
        active_rules = json.loads(json.dumps(rules))
        active_rules["strategy"]["stress_de_risk_enabled"] = True
        active_rules_path = Path(benchmark_directory.name) / "active.json"
        active_rules_path.write_text(json.dumps(active_rules))
        no_derisk_rules = json.loads(json.dumps(rules))
        no_derisk_rules["strategy"]["stress_de_risk_enabled"] = False
        no_derisk_path = Path(benchmark_directory.name) / "no_derisk.json"
        no_derisk_path.write_text(json.dumps(no_derisk_rules))
    output = [
        simulate(
            days,
            accounts,
            s,
            args.prices,
            args.clients,
            rules_path=active_rules_path,
            scenario=args.scenario,
        )
        for s in seeds
    ]
    if args.bench:
        no_derisk_output = [
            simulate(
                days,
                accounts,
                seed,
                args.prices,
                args.clients,
                rules_path=no_derisk_path,
                scenario=args.scenario,
            )
            for seed in seeds
        ]
        seed_results = []
        for seed, active_result, no_derisk_result in zip(seeds, output, no_derisk_output):
            for tier in range(1, len(rules["max_volatility_by_tier"]) + 1):
                active = next(row for row in active_result["tiers"] if row["tier"] == tier)
                no_derisk = next(row for row in no_derisk_result["tiers"] if row["tier"] == tier)
                seed_results.append(
                    {
                        "seed": seed,
                        "tier": tier,
                        "active_sharpe": active["sharpe"],
                        "benchmark_sharpe": active["benchmark"]["sharpe"],
                        "active_max_drawdown": active["max_drawdown"],
                        "benchmark_max_drawdown": active["benchmark"]["max_drawdown"],
                        "no_derisk_max_drawdown": no_derisk["max_drawdown"],
                        "active_turnover": active["turnover"],
                        "active_costs": active["transaction_costs"],
                        "benchmark_turnover": active["benchmark"]["turnover"],
                        "benchmark_costs": active["benchmark"]["transaction_costs"],
                        "active_equity_pnl": active["return_contributions"].get("Equity", 0.0),
                        "active_bond_pnl": active["return_contributions"].get("Bond", 0.0),
                        "static_equity_pnl": active["benchmark"]["return_contributions"].get(
                            "Equity", 0.0
                        ),
                        "static_bond_pnl": active["benchmark"]["return_contributions"].get(
                            "Bond", 0.0
                        ),
                        "no_derisk_sharpe": no_derisk["sharpe"],
                        "no_derisk_turnover": no_derisk["turnover"],
                        "no_derisk_costs": no_derisk["transaction_costs"],
                    }
                )
        tier_data = {
            tier: [row for row in seed_results if row["tier"] == tier]
            for tier in range(1, len(rules["max_volatility_by_tier"]) + 1)
        }
        print(
            json.dumps(
                {
                    "seeds": list(seeds),
                    "per_seed_tier": seed_results,
                    "statistics_by_tier": {
                        tier: {
                            strategy: {
                                measure: {
                                    "mean": statistics.fmean(row[key] for row in rows),
                                    "std": statistics.stdev(row[key] for row in rows),
                                }
                                for measure, key in (
                                    ("sharpe", f"{key_prefix}_sharpe"),
                                    ("max_drawdown", f"{key_prefix}_max_drawdown"),
                                )
                            }
                            for strategy, key_prefix in (
                                ("active", "active"),
                                ("static", "benchmark"),
                                ("no_derisk", "no_derisk"),
                            )
                        }
                        | {
                            "mean_turnover_costs": {
                                key: statistics.fmean(row[key] for row in rows)
                                for key in (
                                    "active_turnover",
                                    "active_costs",
                                    "benchmark_turnover",
                                    "benchmark_costs",
                                    "no_derisk_turnover",
                                    "no_derisk_costs",
                                )
                            }
                        }
                        for tier, rows in tier_data.items()
                    },
                    "decomposition_by_tier": {
                        tier: {
                            key: statistics.fmean(row[key] for row in rows)
                            for key in (
                                "active_equity_pnl",
                                "active_bond_pnl",
                                "active_costs",
                                "active_turnover",
                                "static_equity_pnl",
                                "static_bond_pnl",
                                "benchmark_costs",
                                "benchmark_turnover",
                            )
                        }
                        for tier, rows in tier_data.items()
                    },
                },
                indent=2,
            )
        )
        benchmark_directory.cleanup()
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
