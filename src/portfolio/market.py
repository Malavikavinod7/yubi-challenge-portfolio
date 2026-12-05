from __future__ import annotations

import csv
import math
import random
from typing import Any

from portfolio.config import ASSETS, load_rules
from portfolio.models import Instrument


def make_universe(rules: dict[str, Any] | None = None) -> dict[str, Instrument]:
    rules = rules or load_rules()
    equity_count = rules["market_model"]["equity_asset_count"]
    rating_bucket_size = rules["market_model"]["bond_rating_bucket_size"]
    sectors = rules["market_model"]["sectors"]
    ratings = rules["market_model"]["rating_order"]
    out: dict[str, Instrument] = {}
    for i, ticker in enumerate(ASSETS[:-1]):
        cls = "Equity" if i < equity_count else "Bond"
        rating_idx = (
            0
            if i < equity_count
            else min(
                len(ratings) - 2,
                (i - equity_count) // rating_bucket_size,
            )
        )
        out[ticker] = Instrument(
            ticker,
            sectors[i % len(sectors)],
            cls,
            f"ISSUER{i:02}",
            ratings[rating_idx],
            "high" if i < equity_count else "medium",
        )
    out["CASH"] = Instrument("CASH", "Cash", "Cash", "CASH", "AAA", "high")
    return out


def generate_market(
    days: int, seed: int, rules: dict[str, Any] | None = None
) -> list[dict[str, float]]:
    rules = rules or load_rules()
    model = rules["market_model"]
    analytics = rules["analytics"]
    calculation = rules["calculation"]
    probabilities = model["regime_probabilities"]
    long_run = model["annual_log_return_targets"]
    stressed_returns = model["stressed_annual_log_returns"]
    stressed_periods = int(probabilities["stressed"] * analytics["stress_cycle_periods"])
    normal_drift = {
        group: (target - probabilities["stressed"] * stressed_returns[group])
        / probabilities["normal"]
        for group, target in long_run.items()
        if group != "risk_free"
    }
    ratings = model["rating_order"]
    investment_grade_index = ratings.index("BBB")
    rng = random.Random(seed)
    prices = {s: model["normal_price"] for s in ASSETS[:-1]}
    rows = []
    for d in range(days):
        cycle_period = d // analytics["stress_period_days"] % analytics["stress_cycle_periods"]
        stress_offset = (cycle_period - analytics["stress_period_index"]) % analytics[
            "stress_cycle_periods"
        ]
        stressed = stress_offset < stressed_periods
        common = rng.gauss(
            0.0,
            model["normal_common_volatility"]
            if not stressed
            else model["stressed_common_volatility"],
        )
        row = {"CASH": calculation["cash_price"]}
        for i, s in enumerate(ASSETS[:-1]):
            equity_asset = i < model["equity_asset_count"]
            if equity_asset:
                group = "equity"
            else:
                rating_index = min(
                    len(ratings) - 2,
                    (i - model["equity_asset_count"]) // model["bond_rating_bucket_size"],
                )
                group = (
                    "investment_grade_bond"
                    if rating_index <= investment_grade_index
                    else "high_yield_bond"
                )
            drift = stressed_returns[group] if stressed else normal_drift[group]
            vol = model["equity_volatility"] if equity_asset else model["bond_volatility"]
            loading = (
                model["equity_common_loading"] if equity_asset else model["bond_common_loading"]
            )
            prices[s] = max(
                calculation["minimum_price"],
                prices[s]
                * math.exp(
                    drift / calculation["annualization_days"] + common * loading + rng.gauss(0, vol)
                ),
            )
            row[s] = prices[s]
        rows.append(row)
    return rows


def load_prices(path: str, rules: dict[str, Any] | None = None) -> list[dict[str, float]]:
    cash_price = (rules or load_rules())["calculation"]["cash_price"]
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or "date" not in reader.fieldnames:
            raise ValueError("price CSV must have a date column and ticker columns")
        rows = []
        for line in reader:
            row = {k: float(v) for k, v in line.items() if k != "date" and v not in (None, "")}
            if any(not math.isfinite(v) or v < 0 for v in row.values()):
                raise ValueError("price values must be finite and nonnegative")
            row["CASH"] = cash_price
            rows.append(row)
    return rows
