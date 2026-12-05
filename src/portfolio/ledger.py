from __future__ import annotations

import math
import statistics
from typing import Any

from portfolio.agents.manager import PortfolioManager
from portfolio.agents.profiler import ClientProfiler
from portfolio.config import load_rules
from portfolio.models import Client, Instrument


def performance_metrics(
    nav_path: list[float],
    initial_nav: float,
    prices: list[dict[str, float]],
    rules: dict[str, Any] | None = None,
    external_flows: dict[int, float] | None = None,
) -> dict[str, float]:
    calculation = (rules or load_rules())["calculation"]
    annualization_days = calculation["annualization_days"]
    flows = external_flows or {}
    returns = []
    values = [initial_nav]
    previous_account_nav = initial_nav
    for day, account_nav in enumerate(nav_path):
        if previous_account_nav > 0:
            flow = flows.get(day, 0.0)
            period_return = (account_nav + flow) / previous_account_nav - 1
            returns.append(period_return)
            values.append(account_nav if flow == 0 else values[-1] * (1 + period_return))
        previous_account_nav = account_nav
    cash_returns = [0.0] + [
        b.get("CASH", 1.0) / a.get("CASH", 1.0) - 1
        for a, b in zip(prices, prices[1:])
        if a.get("CASH", 1.0) > 0
    ]
    excess = [r - cash_returns[i] for i, r in enumerate(returns)]
    vol = statistics.pstdev(returns) * math.sqrt(annualization_days) if returns else 0.0
    excess_vol = statistics.pstdev(excess) * math.sqrt(annualization_days) if excess else 0.0
    sharpe = statistics.fmean(excess) * annualization_days / excess_vol if excess_vol else 0.0
    final = values[-1]
    annual = (
        (final / initial_nav) ** (annualization_days / max(1, len(returns))) - 1
        if final > 0
        else -1.0
    )
    peak, max_dd = values[0], 0.0
    for value in values:
        peak = max(peak, value)
        max_dd = max(max_dd, (peak - value) / peak if peak else 0.0)
    return {
        "annualized_return": annual,
        "volatility": vol,
        "sharpe": sharpe,
        "max_drawdown": max_dd,
    }


def static_benchmark(
    tier: int,
    prices: list[dict[str, float]],
    rules: dict[str, Any],
    instruments: dict[str, Instrument],
    profiler: ClientProfiler,
) -> dict[str, float]:
    client = Client(f"BENCH{tier}", tier, liquidity_buffer=float(rules["liquidity_buffer_default"]))
    mandate = profiler.profile(client)
    calculation = rules["calculation"]
    weights = PortfolioManager(rules).propose(
        mandate, {"CASH": calculation["cash_price"]}, instruments, {}, False
    )
    initial = calculation["benchmark_initial_nav"]
    nav_path = [initial]
    for prior, row in zip(prices, prices[1:]):
        growth = sum(
            weight * (row.get(ticker, 0.0) / prior[ticker] if prior.get(ticker, 0) > 0 else 0.0)
            for ticker, weight in weights.items()
        )
        nav_path.append(nav_path[-1] * growth)
        weights = (
            {
                ticker: weight
                * (row.get(ticker, 0.0) / prior[ticker] if prior.get(ticker, 0) > 0 else 0.0)
                / growth
                for ticker, weight in weights.items()
            }
            if growth
            else {"CASH": 1.0}
        )
    return performance_metrics(nav_path[1:], initial, prices, rules)


def avg(rows: list[dict[str, Any]], key: str) -> float:
    return statistics.fmean(r[key] for r in rows) if rows else 0.0
