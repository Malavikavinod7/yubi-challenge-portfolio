from __future__ import annotations

from typing import Any


SCENARIOS = (
    "crash_40",
    "rate_shock",
    "downgrade_wave",
    "mass_withdrawal",
    "liquidity_freeze",
    "correlation_one",
)


def apply_scenario(name: str | None, prices: list[dict[str, float]], rules: dict[str, Any]) -> None:
    if name is None:
        return
    if name not in SCENARIOS:
        raise ValueError(f"unknown scenario {name!r}; choose one of {', '.join(SCENARIOS)}")
    settings = rules["scenario_settings"]
    shock_day = int(settings["shock_day"])
    shock_span = int(settings["shock_span_days"])
    if shock_day <= 0 or shock_day >= len(prices):
        raise ValueError(f"scenario {name} requires more than {shock_day} trading days")

    if name == "crash_40":
        factor = float(settings["crash_40_factor"])
        for day, row in enumerate(prices[shock_day:], start=shock_day):
            progress = min(1.0, (day - shock_day + 1) / shock_span)
            scale = factor**progress
            for ticker in row:
                if ticker != "CASH":
                    row[ticker] *= scale
    elif name == "rate_shock":
        factor = float(settings["rate_shock_factor"])
        first_bond_index = rules["market_model"]["equity_asset_count"]
        for day, row in enumerate(prices[shock_day:], start=shock_day):
            progress = min(1.0, (day - shock_day + 1) / shock_span)
            scale = factor**progress
            for ticker in row:
                if (
                    ticker.startswith("A")
                    and ticker[1:].isdigit()
                    and int(ticker[1:]) >= first_bond_index
                ):
                    row[ticker] *= scale
    elif name == "downgrade_wave":
        rules["rating_events"] = settings["downgrade_wave"]
    elif name == "liquidity_freeze":
        frozen_bps = int(settings["liquidity_freeze_cost_bps"])
        rules["transaction_cost_bps_by_liquidity"] = {
            liquidity: frozen_bps for liquidity in rules["transaction_cost_bps_by_liquidity"]
        }
        rules["execution_cost_reserve"] = float(settings["liquidity_freeze_cost_reserve"])
    elif name == "correlation_one":
        anchor = "A00"
        anchor_start = prices[shock_day - 1][anchor]
        baselines = {
            ticker: prices[shock_day - 1][ticker]
            for ticker in prices[shock_day - 1]
            if ticker != "CASH"
        }
        for row in prices[shock_day:]:
            common_factor = row[anchor] / anchor_start
            for ticker, initial in baselines.items():
                row[ticker] = initial * common_factor


def withdrawal_amount(name: str | None, day: int, nav_cents: int, rules: dict[str, Any]) -> int:
    if name != "mass_withdrawal" or day != int(rules["scenario_settings"]["shock_day"]):
        return 0
    return round(nav_cents * float(rules["scenario_settings"]["withdrawal_fraction"]))
