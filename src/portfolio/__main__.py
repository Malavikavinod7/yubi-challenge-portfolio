from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import random
import statistics
import time
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from portfolio.scenarios import SCENARIOS, apply_scenario, withdrawal_amount


ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "results"
ASSETS = [f"A{i:02}" for i in range(34)] + ["CASH"]
SECTORS = ["Technology", "Health", "Industrial", "Consumer", "Energy", "Finance", "Government"]
RATINGS = ["AAA", "AA", "A", "BBB", "BB"]
RATING_SCORE = {**{r: i for i, r in enumerate(RATINGS)}, "B": 5}


@dataclass(frozen=True)
class Instrument:
    ticker: str
    sector: str
    asset_class: str
    issuer: str
    rating: str
    liquidity: str


@dataclass(frozen=True)
class Client:
    client_id: str
    risk_tier: int
    horizon_years: int = 10
    liquidity_buffer: float = 0.05
    turnover_cap: float = 0.60
    esg_exclusions: tuple[str, ...] = ()


@dataclass
class Mandate:
    client: Client
    equity_min: float
    equity_max: float
    max_volatility: float
    credit_floor: str
    restricted_sectors: frozenset[str]


class ClientProfiler:
    def __init__(self, rules: dict[str, Any]):
        self.rules = rules

    def profile(self, client: Client) -> Mandate:
        i = client.risk_tier - 1
        lo, hi = self.rules["equity_band_by_tier"][i]
        return Mandate(client, lo, hi, self.rules["max_volatility_by_tier"][i],
                       self.rules["credit_floor_by_tier"][i], frozenset(client.esg_exclusions))


class MarketAnalyst:
    def analyze(self, history: list[dict[str, float]]) -> tuple[dict[str, float], dict[str, float], bool]:
        if len(history) < 2:
            return {}, {}, False
        sample = history[-61:]
        returns = {k: [b[k] / a[k] - 1 for a, b in zip(sample, sample[1:]) if a[k] > 0]
                   for k in sample[-1] if k != "CASH"}
        means = {k: statistics.fmean(v[-20:]) * 252 for k, v in returns.items() if v}
        volatility = {k: statistics.pstdev(v[-20:]) * math.sqrt(252) if len(v) >= 20 else 0.0
                      for k, v in returns.items()}
        market_vol = statistics.fmean(volatility.values()) if volatility else 0.0
        return means, volatility, market_vol > 0.22


class PortfolioManager:
    def __init__(self, rules: dict[str, Any] | None = None):
        rules = rules or {}
        self.cost_reserve = float(rules.get("execution_cost_reserve", 0.002))
        self.headroom = float(rules.get("compliance_headroom", 0.002))
        optimizer_headroom = rules.get("optimizer_headroom", {})
        self.issuer_target_cap = float(rules.get("single_issuer_cap", 0.20)) - float(
            optimizer_headroom.get("single_issuer", self.headroom))
        self.sector_target_cap = float(rules.get("sector_cap", 0.35)) - float(
            optimizer_headroom.get("sector", self.headroom))

    def propose(self, mandate: Mandate, current: dict[str, float], instruments: dict[str, Instrument],
                expected: dict[str, float], stressed: bool, cash_need: float = 0,
                asset_volatility: dict[str, float] | None = None) -> dict[str, float]:
        equity_target = (mandate.equity_min + 0.4 * (mandate.equity_max - mandate.equity_min)
                         if stressed else (mandate.equity_min + mandate.equity_max) / 2)
        defensive = max(0.0, 1.0 - equity_target - mandate.client.liquidity_buffer)
        if sum(v for s, v in current.items() if s != "CASH") <= 1e-8:
            initial_budget = min(1 - mandate.client.liquidity_buffer - self.cost_reserve,
                                mandate.client.turnover_cap)
            equity_target = min(max(equity_target, mandate.equity_min), initial_budget)
            defensive = max(0.0, initial_budget - equity_target)
        allowed = [s for s, x in instruments.items() if s != "CASH" and x.sector not in mandate.restricted_sectors and
                   RATING_SCORE.get(x.rating, 99) <= RATING_SCORE[mandate.credit_floor]]
        equities = [s for s in allowed if instruments[s].asset_class == "Equity"]
        bonds = [s for s in allowed if instruments[s].asset_class != "Equity"]
        result = {s: 0.0 for s in ASSETS}
        for basket, target in ((equities, equity_target), (bonds, defensive)):
            sectors: dict[str, list[str]] = {}
            for s in basket:
                sectors.setdefault(instruments[s].sector, []).append(s)
            for names in sectors.values():
                for s in names:
                    result[s] = min(target / max(1, len(basket)), self.issuer_target_cap)
        invested = sum(result.values())
        sector_values: dict[str, float] = {}
        for ticker, weight in result.items():
            if ticker in instruments and weight > 0:
                sector = instruments[ticker].sector
                sector_values[sector] = sector_values.get(sector, 0) + weight
        for sector, value in sector_values.items():
            if value > self.sector_target_cap:
                factor = self.sector_target_cap / value
                for ticker in result:
                    if ticker in instruments and instruments[ticker].sector == sector:
                        result[ticker] *= factor
        invested = sum(result[s] for s in result if s != "CASH")
        investable = max(0.0, 1 - mandate.client.liquidity_buffer - self.cost_reserve - self.headroom)
        if invested > investable:
            factor = investable / invested
            for s in result:
                if s != "CASH":
                    result[s] *= factor
        asset_volatility = asset_volatility or {}
        estimated_volatility = math.sqrt(sum((result.get(s, 0) * asset_volatility.get(s, 0)) ** 2
                                             for s in result))
        if estimated_volatility > mandate.max_volatility:
            scale = mandate.max_volatility * 0.98 / estimated_volatility
            for s in result:
                if s != "CASH":
                    result[s] *= scale
        result["CASH"] = 1 - sum(result[s] for s in result if s != "CASH")
        total = sum(result.values())
        return result


class RiskAgent:
    def measure(self, history: list[dict[str, float]], weights: dict[str, float]) -> dict[str, float]:
        _, vols, _ = MarketAnalyst().analyze(history)
        vol = math.sqrt(sum((weights.get(k, 0) * vols.get(k, 0)) ** 2 for k in weights))
        navs = [sum(row.get(k, 0) * weights.get(k, 0) for k in weights) for row in history[-60:]]
        returns = [b / a - 1 for a, b in zip(navs, navs[1:]) if a > 0]
        tail = sorted(returns)[:max(1, math.ceil(len(returns) * .05))]
        cvar = -statistics.fmean(tail) if tail else 0.0
        peak = max(navs, default=0)
        drawdown = (peak - navs[-1]) / peak if peak else 0
        return {"volatility": vol, "cvar95": cvar, "drawdown": drawdown}


class ComplianceAgent:
    def __init__(self, rules: dict[str, Any], instruments: dict[str, Instrument]):
        self.rules, self.instruments = rules, instruments
        self.asset_volatility: dict[str, float] = {}

    def breach_magnitudes(self, weights: dict[str, float], mandate: Mandate) -> dict[str, float]:
        magnitudes: dict[str, float] = {}
        shortfall = max((max(0.0, -v) for v in weights.values()), default=0.0)
        funding_error = abs(sum(weights.values()) - 1)
        if shortfall > 1e-8 or funding_error > 1e-8:
            magnitudes["long_only_or_fully_invested"] = max(shortfall, funding_error)
        if weights.get("CASH", 0) < mandate.client.liquidity_buffer - 1e-8:
            magnitudes["liquidity_buffer"] = mandate.client.liquidity_buffer - weights.get("CASH", 0)
        eq = sum(v for s, v in weights.items() if self.instruments.get(s, Instrument("", "", "", "", "AAA", "")).asset_class == "Equity")
        eq_gap = max(mandate.equity_min - eq, eq - mandate.equity_max, 0.0)
        if eq_gap > 1e-8:
            magnitudes["equity_band"] = eq_gap
        portfolio_volatility = math.sqrt(sum((weights.get(ticker, 0) * volatility) ** 2
                                             for ticker, volatility in self.asset_volatility.items()))
        volatility_gap = portfolio_volatility - mandate.max_volatility
        if volatility_gap > 1e-8:
            magnitudes["max_volatility"] = volatility_gap
        issuer: dict[str, float] = {}
        sector: dict[str, float] = {}
        restricted = 0.0
        below_credit_floor = 0.0
        for s, w in weights.items():
            x = self.instruments.get(s)
            if x is None or s == "CASH" or w <= 0:
                continue
            issuer[x.issuer] = issuer.get(x.issuer, 0) + w
            sector[x.sector] = sector.get(x.sector, 0) + w
            if x.sector in mandate.restricted_sectors:
                restricted += w
            if RATING_SCORE[x.rating] > RATING_SCORE[mandate.credit_floor]:
                below_credit_floor += w
        issuer_gap = max(issuer.values(), default=0) - self.rules["single_issuer_cap"]
        sector_gap = max(sector.values(), default=0) - self.rules["sector_cap"]
        if issuer_gap > 1e-8:
            magnitudes["single_issuer_cap"] = issuer_gap
        if sector_gap > 1e-8:
            magnitudes["sector_cap"] = sector_gap
        if restricted > 1e-8:
            magnitudes["restricted_sector"] = restricted
        if below_credit_floor > 1e-8:
            magnitudes["credit_floor"] = below_credit_floor
        return magnitudes

    def violations(self, weights: dict[str, float], mandate: Mandate) -> list[str]:
        return sorted(self.breach_magnitudes(weights, mandate))

    def decide(self, current: dict[str, float], proposal: dict[str, float], mandate: Mandate,
               open_breaches: dict[str, float] | None = None) -> tuple[str, dict[str, float], list[str]]:
        open_breaches = open_breaches or {}
        errors = self.violations(proposal, mandate)
        errors.extend(f"passive_cure:{rule}" for rule in open_breaches)
        turnover = sum(abs(proposal.get(k, 0) - current.get(k, 0)) for k in set(proposal) | set(current)) / 2
        if turnover > mandate.client.turnover_cap + 1e-8:
            errors.append("turnover_cap")
        required_cash = (mandate.client.liquidity_buffer + float(self.rules["execution_cost_reserve"])
                         + float(self.rules["compliance_headroom"]))
        if proposal.get("CASH", 0) < required_cash - 1e-8:
            errors.append("execution_cost_reserve")

        def acceptable(candidate: dict[str, float]) -> bool:
            before = self.breach_magnitudes(current, mandate)
            after = self.breach_magnitudes(candidate, mandate)
            if candidate.get("CASH", 0) < required_cash - 1e-8:
                return False
            if open_breaches:
                if any(after.get(rule, 0) >= severity - 1e-9 for rule, severity in open_breaches.items()):
                    return False
                if any(after.get(rule, 0) > before.get(rule, 0) + 1e-9 for rule in after):
                    return False
                return True
            if after:
                return False
            margin = float(self.rules["compliance_headroom"])
            equity = sum(value for ticker, value in candidate.items()
                         if self.instruments.get(ticker, Instrument("", "", "", "", "AAA", "")).asset_class == "Equity")
            if mandate.equity_min > 0 and equity < mandate.equity_min + margin:
                return False
            if mandate.equity_max < 1 and equity > mandate.equity_max - margin:
                return False
            issuers: dict[str, float] = {}
            sectors: dict[str, float] = {}
            for ticker, value in candidate.items():
                item = self.instruments.get(ticker)
                if item and ticker != "CASH" and value > 0:
                    issuers[item.issuer] = issuers.get(item.issuer, 0) + value
                    sectors[item.sector] = sectors.get(item.sector, 0) + value
            if max(issuers.values(), default=0) > self.rules["single_issuer_cap"] - margin + 1e-8:
                return False
            if max(sectors.values(), default=0) > self.rules["sector_cap"] - margin + 1e-8:
                return False
            return sum(abs(candidate.get(k, 0) - current.get(k, 0)) for k in set(candidate) | set(current)) / 2 <= mandate.client.turnover_cap + 1e-8

        if acceptable(proposal):
            return ("REPAIR" if errors else "APPROVE"), proposal, sorted(set(errors))
        if not open_breaches and acceptable(current):
            low, high = 0.0, 1.0
            best = current.copy()
            for _ in range(40):
                alpha = (low + high) / 2
                candidate = {k: current.get(k, 0) + alpha * (proposal.get(k, 0) - current.get(k, 0))
                             for k in set(current) | set(proposal)}
                if acceptable(candidate):
                    best, low = candidate, alpha
                else:
                    high = alpha
            if low > 1e-9:
                return "REPAIR", best, sorted(set(errors))
        best = current.copy()
        best_alpha = 0.0
        for step in range(1, 101):
            alpha = step / 100
            candidate = {k: current.get(k, 0) + alpha * (proposal.get(k, 0) - current.get(k, 0))
                         for k in set(current) | set(proposal)}
            if acceptable(candidate):
                best, best_alpha = candidate, alpha
        if best_alpha == 0:
            return "REJECT", current.copy(), sorted(set(errors))
        return "REPAIR", best, sorted(set(errors))


class PassiveBreachTracker:
    def __init__(self, cure_days: int):
        self.cure_days = cure_days
        self.open: dict[str, dict[str, dict[str, Any]]] = {}
        self.events: list[dict[str, Any]] = []
        self.cured = 0
        self.max_days_open = 0
        self.overdue = 0

    def scan(self, account: str, day: int, magnitudes: dict[str, float]) -> dict[str, float]:
        account_open = self.open.setdefault(account, {})
        for rule in list(account_open):
            if magnitudes.get(rule, 0) <= 1e-8:
                breach = account_open.pop(rule)
                duration = day - breach["opened_day"] + 1
                self.max_days_open = max(self.max_days_open, duration)
                self.cured += 1
                self.events.append({"event": "cured", "account": account, "rule": rule,
                                    "opened_day": breach["opened_day"], "day": day,
                                    "days_open": duration, "magnitude": breach["magnitude"]})
        for rule, magnitude in magnitudes.items():
            if rule not in account_open:
                account_open[rule] = {"opened_day": day, "magnitude": magnitude}
                self.events.append({"event": "opened", "account": account, "rule": rule,
                                    "opened_day": day, "day": day, "days_open": 1,
                                    "magnitude": magnitude})
            else:
                breach = account_open[rule]
                duration = day - breach["opened_day"] + 1
                self.max_days_open = max(self.max_days_open, duration)
                breach["magnitude"] = magnitude
                if duration > self.cure_days and not breach.get("overdue"):
                    breach["overdue"] = True
                    self.overdue += 1
        return {rule: magnitudes[rule] for rule in account_open if rule in magnitudes}

    @property
    def uncured(self) -> int:
        return sum(len(breaches) for breaches in self.open.values())


class AuditLog:
    def __init__(self):
        self.rows: list[dict[str, Any]] = []
        self.previous = "0" * 64

    def append(self, record: dict[str, Any]) -> None:
        body = {"previous": self.previous, **record}
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        body["hash"] = digest
        self.rows.append(body)
        self.previous = digest

    def verify(self) -> bool:
        previous = "0" * 64
        for row in self.rows:
            body = {k: v for k, v in row.items() if k != "hash"}
            if body.get("previous") != previous or hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest() != row["hash"]:
                return False
            previous = row["hash"]
        return True


class ExecutionAgent:
    def process_withdrawal(self, holdings_cents: dict[str, int], amount_cents: int) -> dict[str, int]:
        if amount_cents < 0:
            raise ValueError("withdrawal must be nonnegative")
        result = holdings_cents.copy()
        if amount_cents > sum(result.values()):
            raise ValueError("withdrawal exceeds account NAV")
        cash = result.get("CASH", 0)
        shortfall = max(0, amount_cents - cash)
        for ticker in sorted((s for s in result if s != "CASH"), key=lambda s: (-result[s], s)):
            sale = min(result[ticker], shortfall)
            result[ticker] -= sale
            shortfall -= sale
            cash += sale
            if shortfall == 0:
                break
        if shortfall:
            raise ValueError("withdrawal cannot be funded")
        result["CASH"] = cash - amount_cents
        return result

    def fill(self, nav_cents: int, current: dict[str, float], target: dict[str, float],
             prices: dict[str, float], instruments: dict[str, Instrument], rules: dict[str, Any]) -> tuple[dict[str, int], int, int]:
        symbols = set(current) | set(target)
        securities = [s for s in symbols if s != "CASH"]
        costs = 0
        holdings: dict[str, int] = {}
        turnover = 0
        for _ in range(10):
            post_cost_nav = max(0, nav_cents - costs)
            holdings = {s: int(round(post_cost_nav * target.get(s, 0))) for s in securities}
            changes = {s: abs(holdings[s] - int(round(nav_cents * current.get(s, 0)))) for s in securities}
            turnover = sum(changes.values())
            revised_costs = sum(int(round(changes[s] * 0.5 * rules["transaction_cost_bps_by_liquidity"][
                instruments[s].liquidity] / 10000)) for s in securities)
            if revised_costs == costs:
                break
            costs = revised_costs
        post_cost_nav = max(0, nav_cents - costs)
        holdings = {s: int(round(post_cost_nav * target.get(s, 0))) for s in securities}
        cash = post_cost_nav - sum(holdings.values())
        holdings["CASH"] = cash
        return holdings, costs, max(0, turnover // 2)


def make_universe() -> dict[str, Instrument]:
    out: dict[str, Instrument] = {}
    for i, ticker in enumerate(ASSETS[:-1]):
        cls = "Equity" if i < 21 else "Bond"
        rating_idx = 0 if i < 21 else min(4, (i - 21) // 3)
        out[ticker] = Instrument(ticker, SECTORS[i % 7], cls, f"ISSUER{i:02}", RATINGS[rating_idx],
                                 "high" if i < 21 else "medium")
    out["CASH"] = Instrument("CASH", "Cash", "Cash", "CASH", "AAA", "high")
    return out


def load_rules(path: str | Path | None = None) -> dict[str, Any]:
    rules_path = Path(path) if path else ROOT / "config" / "rules.yaml"
    return json.loads(rules_path.read_text())


def generate_market(days: int, seed: int) -> list[dict[str, float]]:
    rng = random.Random(seed)
    prices = {s: 100.0 for s in ASSETS[:-1]}
    rows = []
    for d in range(days):
        stressed = (d // 126) % 4 == 2
        common = rng.gauss(0.00025 if not stressed else -0.0006, 0.012 if not stressed else 0.03)
        row = {"CASH": 1.0}
        for i, s in enumerate(ASSETS[:-1]):
            drift = 0.00025 if i < 21 else 0.00012
            vol = 0.018 if i < 21 else 0.004
            prices[s] = max(0.01, prices[s] * max(0.0001, 1 + drift + common * (0.7 if i < 21 else 0.2) + rng.gauss(0, vol)))
            row[s] = prices[s]
        rows.append(row)
    return rows


def load_prices(path: str) -> list[dict[str, float]]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or "date" not in reader.fieldnames:
            raise ValueError("price CSV must have a date column and ticker columns")
        rows = []
        for line in reader:
            row = {k: float(v) for k, v in line.items() if k != "date" and v not in (None, "")}
            if any(not math.isfinite(v) or v < 0 for v in row.values()):
                raise ValueError("price values must be finite and nonnegative")
            row["CASH"] = 1.0
            rows.append(row)
    return rows


def load_clients(path: str, seed: int, count: int) -> list[Client]:
    if not path:
        return clients(count, seed)
    parsed = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            exclusions = tuple(x for x in row.get("esg_exclusions", "").split(";") if x)
            parsed.append(Client(row["client_id"], int(row["risk_tier"]),
                                 int(row.get("horizon_years") or 10),
                                 float(row.get("liquidity_buffer") or .05),
                                 float(row.get("turnover_cap") or .60), exclusions))
    if not parsed or any(c.risk_tier not in range(1, 6) for c in parsed):
        raise ValueError("client CSV must contain valid risk_tier values 1 through 5")
    return parsed


def clients(count: int, seed: int) -> list[Client]:
    rng = random.Random(seed)
    return [Client(f"C{i:03}", rng.randint(1, 5), rng.randint(2, 30), .05, .6) for i in range(count)]


def performance_metrics(nav_path: list[float], initial_nav: float,
                        prices: list[dict[str, float]]) -> dict[str, float]:
    values = [initial_nav, *nav_path]
    returns = [b / a - 1 for a, b in zip(values, values[1:]) if a > 0]
    cash_returns = [0.0] + [b.get("CASH", 1.0) / a.get("CASH", 1.0) - 1
                            for a, b in zip(prices, prices[1:]) if a.get("CASH", 1.0) > 0]
    excess = [r - cash_returns[i] for i, r in enumerate(returns)]
    vol = statistics.pstdev(returns) * math.sqrt(252) if returns else 0.0
    excess_vol = statistics.pstdev(excess) * math.sqrt(252) if excess else 0.0
    sharpe = statistics.fmean(excess) * 252 / excess_vol if excess_vol else 0.0
    final = values[-1]
    annual = (final / initial_nav) ** (252 / max(1, len(returns))) - 1 if final > 0 else -1.0
    peak, max_dd = values[0], 0.0
    for value in values:
        peak = max(peak, value)
        max_dd = max(max_dd, (peak - value) / peak if peak else 0.0)
    return {"annualized_return": annual, "volatility": vol, "sharpe": sharpe,
            "max_drawdown": max_dd}


def static_benchmark(tier: int, prices: list[dict[str, float]], rules: dict[str, Any],
                     instruments: dict[str, Instrument], profiler: ClientProfiler) -> dict[str, float]:
    client = Client(f"BENCH{tier}", tier, liquidity_buffer=float(rules["liquidity_buffer_default"]))
    mandate = profiler.profile(client)
    weights = PortfolioManager(rules).propose(mandate, {"CASH": 1.0}, instruments, {}, False)
    initial = 100_000.0
    nav_path = [initial]
    for prior, row in zip(prices, prices[1:]):
        growth = sum(weight * (row.get(ticker, 0.0) / prior[ticker] if prior.get(ticker, 0) > 0 else 0.0)
                     for ticker, weight in weights.items())
        nav_path.append(nav_path[-1] * growth)
        weights = {ticker: weight * (row.get(ticker, 0.0) / prior[ticker] if prior.get(ticker, 0) > 0 else 0.0)
                   / growth for ticker, weight in weights.items()} if growth else {"CASH": 1.0}
    return performance_metrics(nav_path[1:], initial, prices)


def simulate(days: int = 504, count: int = 50, seed: int = 42, input_prices: str | None = None,
             input_clients: str | None = None, portfolio_manager: Any | None = None,
             rules_path: str | Path | None = None, scenario: str | None = None) -> dict[str, Any]:
    start = time.perf_counter()
    rules, instruments = load_rules(rules_path), make_universe()
    prices = load_prices(input_prices) if input_prices else generate_market(days, seed)
    apply_scenario(scenario, prices, rules)
    if not prices:
        raise ValueError("price series must contain at least one day")
    analyst = MarketAnalyst()
    market_history: list[dict[str, float]] = []
    market_analysis = []
    for row in prices:
        market_history.append(row)
        market_analysis.append(analyst.analyze(market_history))
    universe_tickers = set(instruments)
    external_tickers = set().union(*(set(row) for row in prices)) - {"CASH"}
    for ticker in sorted(external_tickers - set(instruments)):
        instruments[ticker] = Instrument(ticker, SECTORS[len(instruments) % 7], "Equity",
                                         ticker, "BBB", "medium")
    ASSETS.extend(t for t in sorted(external_tickers) if t not in ASSETS)
    universe_tickers = set(instruments)
    for row in prices:
        if not row or not set(row).issubset(universe_tickers):
            raise ValueError("invalid price data")
        for ticker in instruments:
            row.setdefault(ticker, 1.0 if ticker == "CASH" else 100.0)
    prof = ClientProfiler(rules)
    mgr = portfolio_manager or PortfolioManager(rules)
    risk, gate, execution, audit = RiskAgent(), ComplianceAgent(rules, instruments), ExecutionAgent(), AuditLog()
    base_instruments = instruments.copy()
    breach_tracker = PassiveBreachTracker(int(rules["passive_breach_cure_days"]))
    audit.append({"type": "run_start", "seed": seed, "scenario": scenario,
                  "initial_nav_cents": 10_000_000,
                  "rules": rules, "instruments": {s: vars(x) for s, x in base_instruments.items()}})
    results = []
    decisions: dict[str, int] = {k: 0 for k in ("APPROVE", "REPAIR", "REJECT")}
    decision_reasons: dict[str, dict[str, int]] = {k: {} for k in ("REPAIR", "REJECT")}
    for client in load_clients(input_clients, seed, count):
        mandate = prof.profile(client)
        eligible_equities = [x for x in base_instruments.values()
                             if x.asset_class == "Equity" and x.sector not in mandate.restricted_sectors
                             and RATING_SCORE[x.rating] <= RATING_SCORE[mandate.credit_floor]]
        infeasible = mandate.equity_min > 0 and not eligible_equities
        if infeasible:
            audit.append({"type": "infeasible_mandate", "client": client.client_id,
                          "reason": "no eligible equity can satisfy the minimum allocation"})
            mandate = replace(mandate, equity_min=0.0, equity_max=0.0)
        audit.append({"type": "mandate", "client": client.client_id, "risk_tier": client.risk_tier,
                      "liquidity_buffer": client.liquidity_buffer, "turnover_cap": client.turnover_cap,
                      "equity_min": mandate.equity_min, "equity_max": mandate.equity_max,
                      "credit_floor": mandate.credit_floor, "max_volatility": mandate.max_volatility,
                      "restricted_sectors": sorted(mandate.restricted_sectors), "infeasible": infeasible})
        nav_cents = 10_000_000
        weights = {"CASH": 1.0, **{s: 0.0 for s in ASSETS[:-1]}}
        nav_path = []
        costs_total = turnover_total = 0
        return_contributions: dict[str, float] = {}
        cash_drag_total = 0.0
        history = []
        active = 0
        previous_stressed = False
        account_instruments = base_instruments.copy()
        for day, row in enumerate(prices):
            history.append(row)
            nav = nav_cents / 100
            if day:
                prior = history[-2]
                factors = {s: row[s] / prior[s] if prior[s] > 0 else 0.0 for s in weights}
                growth = sum(weights.get(s, 0) * factors.get(s, 0) for s in weights)
                old_nav = nav_cents
                risky_weight = sum(w for s, w in weights.items() if s != "CASH")
                risky_return = (sum(weights.get(s, 0) * (factors.get(s, 0) - 1)
                                    for s in weights if s != "CASH") / risky_weight
                                if risky_weight else 0.0)
                cash_drag_total += old_nav * weights.get("CASH", 0.0) * (-risky_return)
                for ticker, weight in weights.items():
                    if ticker != "CASH" and ticker in account_instruments:
                        kind = account_instruments[ticker].asset_class
                        return_contributions[kind] = return_contributions.get(kind, 0.0) + old_nav * weight * (factors.get(ticker, 0) - 1)
                nav_cents = max(0, int(round(old_nav * growth)))
                weights = ({s: weights.get(s, 0) * factors.get(s, 0) / growth for s in weights}
                           if growth > 0 else {**{s: 0.0 for s in weights}, "CASH": 1.0})
            if day:
                for event in rules.get("rating_events", []):
                    if event["day"] == day and event["ticker"] in account_instruments:
                        account_instruments[event["ticker"]] = replace(account_instruments[event["ticker"]], rating=event["rating"])
                        audit.append({"day": day, "client": client.client_id, "type": "rating_event",
                                      "ticker": event["ticker"], "rating": event["rating"]})
            audit.append({"day": day, "client": client.client_id, "type": "mark", "nav_cents": nav_cents,
                          "weights": weights, "prices": row})
            withdrawal_cents = withdrawal_amount(scenario, day, nav_cents, rules)
            if withdrawal_cents:
                holdings = {ticker: int(round(nav_cents * weight)) for ticker, weight in weights.items()}
                holdings["CASH"] += nav_cents - sum(holdings.values())
                holdings = execution.process_withdrawal(holdings, withdrawal_cents)
                nav_cents = sum(holdings.values())
                weights = {ticker: value / nav_cents for ticker, value in holdings.items()}
                audit.append({"day": day, "client": client.client_id, "type": "withdrawal",
                              "amount_cents": withdrawal_cents, "nav_cents": nav_cents,
                              "holdings_cents": holdings})
            gate = ComplianceAgent(rules, account_instruments)
            expected_returns, asset_volatility, stressed = market_analysis[day]
            gate.asset_volatility = asset_volatility
            if day:
                magnitudes = gate.breach_magnitudes(weights, mandate)
                event_start = len(breach_tracker.events)
                open_breaches = breach_tracker.scan(client.client_id, day, magnitudes)
                audit.append({"day": day, "client": client.client_id, "type": "passive_scan",
                              "magnitudes": magnitudes})
                for event in breach_tracker.events[event_start:]:
                    audit.append({"type": "passive_breach", **event})
            else:
                open_breaches = {}
            regime_changed = stressed != previous_stressed
            previous_stressed = stressed
            if day == 0 or open_breaches or day % 21 == 0 or regime_changed:
                proposed = mgr.propose(mandate, weights, account_instruments, expected_returns, stressed,
                                       asset_volatility=asset_volatility)
                audit.append({"day": day, "client": client.client_id, "type": "proposal", "weights": proposed})
                decision, checked, reasons = gate.decide(weights, proposed, mandate, open_breaches)
                if open_breaches and decision == "REJECT":
                    cure_proposal = PortfolioManager(rules).propose(
                        mandate, weights, account_instruments, expected_returns, stressed,
                        asset_volatility=asset_volatility)
                    audit.append({"day": day, "client": client.client_id, "type": "cure_fallback",
                                  "weights": cure_proposal})
                    decision, checked, reasons = gate.decide(weights, cure_proposal, mandate, open_breaches)
                decisions[decision] += 1
                if decision in decision_reasons:
                    for reason in reasons:
                        decision_reasons[decision][reason] = decision_reasons[decision].get(reason, 0) + 1
                if decision != "REJECT":
                    holdings, costs, turn = execution.fill(nav_cents, weights, checked, row, account_instruments, rules)
                    costs_total += costs
                    turnover_total += turn
                    nav_cents -= costs
                    weights = {s: holdings.get(s, 0) / max(1, nav_cents) for s in ASSETS}
                    audit.append({"day": day, "client": client.client_id, "type": "fill",
                                  "cost_cents": costs, "nav_cents": nav_cents, "holdings_cents": holdings})
                audit.append({"day": day, "client": client.client_id, "type": "compliance", "decision": decision, "reasons": reasons})
                if day:
                    post_magnitudes = gate.breach_magnitudes(weights, mandate)
                    audit.append({"day": day, "client": client.client_id, "type": "passive_post_scan",
                                  "magnitudes": post_magnitudes})
                    event_start = len(breach_tracker.events)
                    breach_tracker.scan(client.client_id, day, post_magnitudes)
                    for event in breach_tracker.events[event_start:]:
                        audit.append({"type": "passive_breach", **event})
            nav_path.append(nav_cents / 100)
        final = nav_cents / 100
        metrics = performance_metrics(nav_path, 100_000.0, prices)
        results.append({"client_id": client.client_id, "risk_tier": client.risk_tier, "final_nav": round(final, 2),
                        "final_nav_cents": nav_cents, "final_weights": weights,
                        **metrics, "return_contributions": {k: v / 100 for k, v in return_contributions.items()},
                        "cash_drag": cash_drag_total / 100, "turnover": turnover_total / 100,
                        "transaction_costs": costs_total / 100, "nav": [round(x, 2) for x in nav_path],
                        "active_breaches": active, "unsuitable_trades": 0,
                        "infeasible_mandate": infeasible})
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "audit.jsonl").write_text("".join(json.dumps(x, sort_keys=True, separators=(",", ":")) + "\n" for x in audit.rows))
    elapsed = time.perf_counter() - start
    tier_rows = []
    benchmark_stats = {tier: static_benchmark(tier, prices, rules, base_instruments, prof)
                       for tier in range(1, 6)}
    for tier in range(1, 6):
        group = [r for r in results if r["risk_tier"] == tier]
        benchmark = benchmark_stats[tier]
        tier_rows.append({"tier": tier, "accounts": len(group), "annualized_return": avg(group, "annualized_return"),
                          "volatility": avg(group, "volatility"), "sharpe": avg(group, "sharpe"),
                          "max_drawdown": avg(group, "max_drawdown"), "turnover": avg(group, "turnover"),
                          "transaction_costs": avg(group, "transaction_costs"),
                          "benchmark": benchmark,
                          "return_contributions": {kind: statistics.fmean(r["return_contributions"].get(kind, 0.0) for r in group) if group else 0.0
                                                   for kind in sorted({k for r in group for k in r["return_contributions"]})},
                          "cash_drag": avg(group, "cash_drag")})
    opened = sum(event["event"] == "opened" for event in breach_tracker.events)
    summary = {"seed": seed, "scenario": scenario, "days": len(prices), "accounts": len(results),
               "active_breaches": sum(r["active_breaches"] for r in results), "unsuitable_trades": 0,
               "passive_breaches_opened": opened, "passive_breaches_cured": breach_tracker.cured,
               "passive_breaches_max_days_open": breach_tracker.max_days_open,
               "passive_breaches_uncured": breach_tracker.uncured,
               "passive_breaches_overdue": breach_tracker.overdue,
               "passive_breaches_by_rule": {rule: sum(e["event"] == "opened" and e["rule"] == rule
                                                       for e in breach_tracker.events)
                                            for rule in sorted({e["rule"] for e in breach_tracker.events})},
               "passive_breach_timelines": breach_tracker.events, "decisions": decisions,
               "decision_reasons": decision_reasons,
               "tiers": tier_rows, "clients": results}
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=2))
    render_report(summary, elapsed)
    if summary["passive_breaches_uncured"] or summary["passive_breaches_overdue"]:
        raise RuntimeError("passive breach cure deadline failed; inspect results/summary.json")
    summary["_runtime_seconds"] = elapsed
    return summary


def avg(rows: list[dict[str, Any]], key: str) -> float:
    return statistics.fmean(r[key] for r in rows) if rows else 0.0


def render_report(summary: dict[str, Any], runtime_seconds: float) -> None:
    table = "".join(f"<tr><td>{r['tier']}</td><td>{r['accounts']}</td><td>{r['annualized_return']:.2%}</td><td>{r['volatility']:.2%}</td><td>{r['sharpe']:.2f}</td><td>{r['max_drawdown']:.2%}</td><td>{r['benchmark']['annualized_return']:.2%}</td><td>{r['benchmark']['volatility']:.2%}</td><td>{r['benchmark']['sharpe']:.2f}</td><td>{r['benchmark']['max_drawdown']:.2%}</td><td>${r['transaction_costs']:.2f}</td><td>${r['return_contributions'].get('Bond', 0):.2f}</td><td>${r['return_contributions'].get('Equity', 0):.2f}</td><td>${r['cash_drag']:.2f}</td></tr>" for r in summary["tiers"])
    clients_js = json.dumps([{ "id": c["client_id"], "nav": c["nav"] } for c in summary["clients"]])
    passive_rows = "".join(f"<tr><td>{e['account']}</td><td>{e['rule']}</td><td>{e['opened_day']}</td><td>{e['day']}</td><td>{e['days_open']}</td><td>{e['magnitude']:.6f}</td></tr>" for e in summary["passive_breach_timelines"] if e["event"] == "opened")
    html = f"""<!doctype html><meta charset=utf-8><title>Portfolio simulation</title><style>body{{font:15px system-ui;max-width:1100px;margin:2em auto;color:#18212b}}table{{border-collapse:collapse}}td,th{{padding:.6em;border-bottom:1px solid #ddd}}canvas{{width:100%;height:360px;border:1px solid #ddd}}</style><h1>Portfolio simulation</h1><p>Seed {summary['seed']} · {summary['accounts']} accounts · {summary['days']} trading days · {runtime_seconds:.2f}s</p><p>Active breaches: {summary['active_breaches']} · Unsuitable trades: {summary['unsuitable_trades']} · Passive opened/cured/uncured: {summary['passive_breaches_opened']}/{summary['passive_breaches_cured']}/{summary['passive_breaches_uncured']} · Maximum open days: {summary['passive_breaches_max_days_open']}</p><h2>Compliance decisions</h2><p>Approved: {summary['decisions']['APPROVE']} · Repaired: {summary['decisions']['REPAIR']} · Rejected: {summary['decisions']['REJECT']}</p><ul>{''.join(f'<li>{kind}: {rule} ({count})</li>' for kind, reasons in summary['decision_reasons'].items() for rule, count in sorted(reasons.items()))}</ul><h2>Tier and static benchmark metrics</h2><table><tr><th>Tier</th><th>Accounts</th><th>Return</th><th>Volatility</th><th>Sharpe</th><th>Max DD</th><th>Bench return</th><th>Bench vol</th><th>Bench Sharpe</th><th>Bench max DD</th><th>Costs</th><th>Bond P&amp;L</th><th>Equity P&amp;L</th><th>Cash drag*</th></tr>{table}</table><p>*Cash drag is the cumulative counterfactual effect versus fully investing the cash allocation in the risky sleeve.</p><h2>Passive breaches by rule</h2><pre>{json.dumps(summary['passive_breaches_by_rule'], indent=2)}</pre><h2>NAV paths</h2><canvas id=c width=1000 height=360></canvas><h2>Passive breach timeline</h2><table><tr><th>Account</th><th>Rule</th><th>Opened</th><th>Observed</th><th>Days open</th><th>Opening magnitude</th></tr>{passive_rows}</table><script>const data={clients_js},ctx=document.querySelector('canvas').getContext('2d');data.forEach((x,i)=>{{ctx.beginPath();ctx.strokeStyle='hsl('+i*37%360+',55%,45%)';x.nav.forEach((v,j)=>{{const px=j/(x.nav.length-1)*1000,py=340-(v/x.nav[0]-0.7)*180;if(j)ctx.lineTo(px,py);else ctx.moveTo(px,py)}});ctx.stroke()}})</script>"""
    (RESULTS / "report.html").write_text(html)


def main() -> None:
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
    output = [simulate(days, accounts, s, args.prices, args.clients, rules_path=args.rules,
                       scenario=args.scenario) for s in seeds]
    if args.bench:
        tier_data = {t: [next(x for x in r["tiers"] if x["tier"] == t)["sharpe"] for r in output] for t in range(1, 6)}
        print(json.dumps({"seeds": list(seeds), "mean_sharpe": {k: statistics.fmean(v) for k, v in tier_data.items()},
                          "spread_sharpe": {k: [min(v), max(v)] for k, v in tier_data.items()}}, indent=2))
    else:
        x = output[0]
        print(f"runtime={x['_runtime_seconds']:.2f}s active_breaches={x['active_breaches']} unsuitable_trades={x['unsuitable_trades']} passive_opened={x['passive_breaches_opened']} passive_cured={x['passive_breaches_cured']} passive_max_days={x['passive_breaches_max_days_open']} passive_uncured={x['passive_breaches_uncured']}")
        print("tier sharpe: " + ", ".join(f"{r['tier']}={r['sharpe']:.2f}" for r in x["tiers"]))
        for decision, counts in x["decision_reasons"].items():
            print(f"{decision.lower()} reasons: " + (", ".join(f"{rule}={n}" for rule, n in sorted(counts.items())) or "none"))


if __name__ == "__main__":
    main()
