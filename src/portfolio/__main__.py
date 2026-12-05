from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import math
import random
import statistics
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from portfolio.scenarios import SCENARIOS, apply_scenario, withdrawal_amount


ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "results"
DEFAULT_RULES = json.loads((ROOT / "config" / "rules.yaml").read_text())
ASSETS = [f"A{i:02}" for i in range(DEFAULT_RULES["market_model"]["risky_asset_count"])] + ["CASH"]
LOGGER = logging.getLogger(__name__)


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
    horizon_years: int | None = None
    liquidity_buffer: float | None = None
    turnover_cap: float | None = None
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
        client = replace(
            client,
            horizon_years=(
                self.rules["clients"]["default_horizon_years"]
                if client.horizon_years is None
                else client.horizon_years
            ),
            liquidity_buffer=(
                self.rules["liquidity_buffer_default"]
                if client.liquidity_buffer is None
                else client.liquidity_buffer
            ),
            turnover_cap=(
                self.rules["turnover_cap_default"]
                if client.turnover_cap is None
                else client.turnover_cap
            ),
        )
        i = client.risk_tier - self.rules["clients"]["minimum_tier"]
        lo, hi = self.rules["equity_band_by_tier"][i]
        return Mandate(
            client,
            lo,
            hi,
            self.rules["max_volatility_by_tier"][i],
            self.rules["credit_floor_by_tier"][i],
            frozenset(client.esg_exclusions),
        )


class MarketAnalyst:
    def __init__(self, rules: dict[str, Any] | None = None):
        self.rules = rules or load_rules()

    def analyze(
        self, history: list[dict[str, float]]
    ) -> tuple[dict[str, float], dict[str, float], bool]:
        if len(history) < 2:
            return {}, {}, False
        analytics = self.rules["analytics"]
        annualization_days = self.rules["calculation"]["annualization_days"]
        return_window = analytics["return_window_days"]
        sample = history[-analytics["history_days"] :]
        returns = {
            k: [b[k] / a[k] - 1 for a, b in zip(sample, sample[1:]) if a[k] > 0]
            for k in sample[-1]
            if k != "CASH"
        }
        means = {
            k: statistics.fmean(v[-return_window:]) * annualization_days
            for k, v in returns.items()
            if v
        }
        volatility = {
            k: statistics.pstdev(v[-return_window:]) * math.sqrt(annualization_days)
            if len(v) >= return_window
            else 0.0
            for k, v in returns.items()
        }
        market_vol = statistics.fmean(volatility.values()) if volatility else 0.0
        return means, volatility, market_vol > analytics["stress_market_volatility"]


class PortfolioManager:
    def __init__(self, rules: dict[str, Any] | None = None):
        rules = rules or load_rules()
        self.cost_reserve = float(rules["execution_cost_reserve"])
        self.rules = rules
        self.headroom = float(rules["compliance_headroom"])
        self.tolerance = float(rules["numeric_tolerances"]["compliance"])
        self.progress_tolerance = float(rules["numeric_tolerances"]["progress"])
        self.volatility_target_factor = float(rules["strategy"]["volatility_target_factor"])
        self.rating_score = {
            rating: index for index, rating in enumerate(rules["market_model"]["rating_order"])
        }
        optimizer_headroom = rules.get("optimizer_headroom", {})
        self.issuer_target_cap = float(rules["single_issuer_cap"]) - float(
            optimizer_headroom["single_issuer"]
        )
        self.sector_target_cap = float(rules["sector_cap"]) - float(optimizer_headroom["sector"])

    def propose(
        self,
        mandate: Mandate,
        current: dict[str, float],
        instruments: dict[str, Instrument],
        expected: dict[str, float],
        stressed: bool,
        cash_need: float = 0,
        asset_volatility: dict[str, float] | None = None,
    ) -> dict[str, float]:
        equity_target = (
            mandate.equity_min
            + self.rules["strategy"]["stress_equity_target_blend"]
            * (mandate.equity_max - mandate.equity_min)
            if stressed
            else (mandate.equity_min + mandate.equity_max) / 2
        )
        defensive = max(0.0, 1.0 - equity_target - mandate.client.liquidity_buffer)
        if sum(v for s, v in current.items() if s != "CASH") <= self.tolerance:
            initial_budget = min(
                1 - mandate.client.liquidity_buffer - self.cost_reserve, mandate.client.turnover_cap
            )
            equity_target = min(max(equity_target, mandate.equity_min), initial_budget)
            defensive = max(0.0, initial_budget - equity_target)
        allowed = [
            s
            for s, x in instruments.items()
            if s != "CASH"
            and x.sector not in mandate.restricted_sectors
            and self.rating_score.get(x.rating, len(self.rating_score))
            <= self.rating_score[mandate.credit_floor]
        ]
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
        investable = max(
            0.0, 1 - mandate.client.liquidity_buffer - self.cost_reserve - self.headroom
        )
        if invested > investable:
            factor = investable / invested
            for s in result:
                if s != "CASH":
                    result[s] *= factor
        asset_volatility = asset_volatility or {}
        estimated_volatility = math.sqrt(
            sum((result.get(s, 0) * asset_volatility.get(s, 0)) ** 2 for s in result)
        )
        if estimated_volatility > mandate.max_volatility:
            scale = mandate.max_volatility * self.volatility_target_factor / estimated_volatility
            for s in result:
                if s != "CASH":
                    result[s] *= scale
        result["CASH"] = 1 - sum(result[s] for s in result if s != "CASH")
        return result


class ComplianceAgent:
    def __init__(self, rules: dict[str, Any], instruments: dict[str, Instrument]):
        self.rules, self.instruments = rules, instruments
        self.asset_volatility: dict[str, float] = {}
        self.tolerance = float(rules["numeric_tolerances"]["compliance"])
        self.progress_tolerance = float(rules["numeric_tolerances"]["progress"])
        self.rating_score = {
            rating: index for index, rating in enumerate(rules["market_model"]["rating_order"])
        }

    def breach_magnitudes(self, weights: dict[str, float], mandate: Mandate) -> dict[str, float]:
        magnitudes: dict[str, float] = {}
        shortfall = max((max(0.0, -v) for v in weights.values()), default=0.0)
        funding_error = abs(sum(weights.values()) - 1)
        if shortfall > self.tolerance or funding_error > self.tolerance:
            magnitudes["long_only_or_fully_invested"] = max(shortfall, funding_error)
        if weights.get("CASH", 0) < mandate.client.liquidity_buffer - self.tolerance:
            magnitudes["liquidity_buffer"] = mandate.client.liquidity_buffer - weights.get(
                "CASH", 0
            )
        eq = sum(
            v
            for s, v in weights.items()
            if self.instruments.get(s, Instrument("", "", "", "", "AAA", "")).asset_class
            == "Equity"
        )
        eq_gap = max(mandate.equity_min - eq, eq - mandate.equity_max, 0.0)
        if eq_gap > self.tolerance:
            magnitudes["equity_band"] = eq_gap
        portfolio_volatility = math.sqrt(
            sum(
                (weights.get(ticker, 0) * volatility) ** 2
                for ticker, volatility in self.asset_volatility.items()
            )
        )
        volatility_gap = portfolio_volatility - mandate.max_volatility
        if volatility_gap > self.tolerance:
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
            if self.rating_score[x.rating] > self.rating_score[mandate.credit_floor]:
                below_credit_floor += w
        issuer_gap = max(issuer.values(), default=0) - self.rules["single_issuer_cap"]
        sector_gap = max(sector.values(), default=0) - self.rules["sector_cap"]
        if issuer_gap > self.tolerance:
            magnitudes["single_issuer_cap"] = issuer_gap
        if sector_gap > self.tolerance:
            magnitudes["sector_cap"] = sector_gap
        if restricted > self.tolerance:
            magnitudes["restricted_sector"] = restricted
        if below_credit_floor > self.tolerance:
            magnitudes["credit_floor"] = below_credit_floor
        return magnitudes

    def violations(self, weights: dict[str, float], mandate: Mandate) -> list[str]:
        return sorted(self.breach_magnitudes(weights, mandate))

    def decide(
        self,
        current: dict[str, float],
        proposal: dict[str, float],
        mandate: Mandate,
        open_breaches: dict[str, float] | None = None,
    ) -> tuple[str, dict[str, float], list[str]]:
        open_breaches = open_breaches or {}
        errors = self.violations(proposal, mandate)
        errors.extend(f"passive_cure:{rule}" for rule in open_breaches)
        turnover = (
            sum(abs(proposal.get(k, 0) - current.get(k, 0)) for k in set(proposal) | set(current))
            / 2
        )
        if turnover > mandate.client.turnover_cap + self.tolerance:
            errors.append("turnover_cap")
        required_cash = (
            mandate.client.liquidity_buffer
            + float(self.rules["execution_cost_reserve"])
            + float(self.rules["compliance_headroom"])
        )
        if proposal.get("CASH", 0) < required_cash - self.tolerance:
            errors.append("execution_cost_reserve")

        def acceptable(candidate: dict[str, float]) -> bool:
            before = self.breach_magnitudes(current, mandate)
            after = self.breach_magnitudes(candidate, mandate)
            if candidate.get("CASH", 0) < required_cash - self.tolerance:
                return False
            if open_breaches:
                if any(
                    after.get(rule, 0) >= severity - self.progress_tolerance
                    for rule, severity in open_breaches.items()
                ):
                    return False
                if any(
                    after.get(rule, 0) > before.get(rule, 0) + self.progress_tolerance
                    for rule in after
                ):
                    return False
                return True
            if after:
                return False
            margin = float(self.rules["compliance_headroom"])
            equity = sum(
                value
                for ticker, value in candidate.items()
                if self.instruments.get(ticker, Instrument("", "", "", "", "AAA", "")).asset_class
                == "Equity"
            )
            if mandate.equity_min > 0 and equity < mandate.equity_min + margin:
                return False
            if mandate.equity_max < 1.0 and equity > mandate.equity_max - margin:
                return False
            issuers: dict[str, float] = {}
            sectors: dict[str, float] = {}
            for ticker, value in candidate.items():
                item = self.instruments.get(ticker)
                if item and ticker != "CASH" and value > 0:
                    issuers[item.issuer] = issuers.get(item.issuer, 0) + value
                    sectors[item.sector] = sectors.get(item.sector, 0) + value
            if (
                max(issuers.values(), default=0)
                > self.rules["single_issuer_cap"] - margin + self.tolerance
            ):
                return False
            if (
                max(sectors.values(), default=0)
                > self.rules["sector_cap"] - margin + self.tolerance
            ):
                return False
            return (
                sum(
                    abs(candidate.get(k, 0) - current.get(k, 0))
                    for k in set(candidate) | set(current)
                )
                / 2
                <= mandate.client.turnover_cap + self.tolerance
            )

        if acceptable(proposal):
            return ("REPAIR" if errors else "APPROVE"), proposal, sorted(set(errors))
        if not open_breaches and acceptable(current):
            low, high = 0.0, 1.0
            best = current.copy()
            for _ in range(self.rules["strategy"]["bisection_iterations"]):
                alpha = (low + high) / 2
                candidate = {
                    k: current.get(k, 0) + alpha * (proposal.get(k, 0) - current.get(k, 0))
                    for k in set(current) | set(proposal)
                }
                if acceptable(candidate):
                    best, low = candidate, alpha
                else:
                    high = alpha
            if low > self.progress_tolerance:
                return "REPAIR", best, sorted(set(errors))
        best = current.copy()
        best_alpha = 0.0
        search_steps = self.rules["strategy"]["repair_search_steps"]
        for step in range(1, search_steps + 1):
            alpha = step / search_steps
            candidate = {
                k: current.get(k, 0) + alpha * (proposal.get(k, 0) - current.get(k, 0))
                for k in set(current) | set(proposal)
            }
            if acceptable(candidate):
                best, best_alpha = candidate, alpha
        if best_alpha <= self.tolerance:
            return "REJECT", current.copy(), sorted(set(errors))
        return "REPAIR", best, sorted(set(errors))


class PassiveBreachTracker:
    def __init__(self, cure_days: int, tolerance: float | None = None):
        self.cure_days = cure_days
        self.tolerance = (
            tolerance
            if tolerance is not None
            else float(load_rules()["numeric_tolerances"]["compliance"])
        )
        self.open: dict[str, dict[str, dict[str, Any]]] = {}
        self.events: list[dict[str, Any]] = []
        self.cured = 0
        self.max_days_open = 0
        self.overdue = 0

    def scan(self, account: str, day: int, magnitudes: dict[str, float]) -> dict[str, float]:
        account_open = self.open.setdefault(account, {})
        for rule in list(account_open):
            if magnitudes.get(rule, 0) <= self.tolerance:
                breach = account_open.pop(rule)
                duration = day - breach["opened_day"] + 1
                self.max_days_open = max(self.max_days_open, duration)
                self.cured += 1
                self.events.append(
                    {
                        "event": "cured",
                        "account": account,
                        "rule": rule,
                        "opened_day": breach["opened_day"],
                        "day": day,
                        "days_open": duration,
                        "magnitude": breach["magnitude"],
                    }
                )
        for rule, magnitude in magnitudes.items():
            if rule not in account_open:
                account_open[rule] = {"opened_day": day, "magnitude": magnitude}
                self.events.append(
                    {
                        "event": "opened",
                        "account": account,
                        "rule": rule,
                        "opened_day": day,
                        "day": day,
                        "days_open": 1,
                        "magnitude": magnitude,
                    }
                )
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
        digest = hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        body["hash"] = digest
        self.rows.append(body)
        self.previous = digest

    def verify(self) -> bool:
        previous = "0" * 64
        for row in self.rows:
            body = {k: v for k, v in row.items() if k != "hash"}
            if (
                body.get("previous") != previous
                or hashlib.sha256(
                    json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest()
                != row["hash"]
            ):
                return False
            previous = row["hash"]
        return True


class ExecutionAgent:
    def process_withdrawal(
        self, holdings_cents: dict[str, int], amount_cents: int
    ) -> dict[str, int]:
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

    def fill(
        self,
        nav_cents: int,
        current: dict[str, float],
        target: dict[str, float],
        prices: dict[str, float],
        instruments: dict[str, Instrument],
        rules: dict[str, Any],
    ) -> tuple[dict[str, int], int, int]:
        symbols = set(current) | set(target)
        calculation = rules["calculation"]
        securities = [s for s in symbols if s != "CASH"]
        costs = 0
        holdings: dict[str, int] = {}
        turnover = 0
        for _ in range(calculation["fill_iterations"]):
            post_cost_nav = max(0, nav_cents - costs)
            holdings = {s: int(round(post_cost_nav * target.get(s, 0))) for s in securities}
            changes = {
                s: abs(holdings[s] - int(round(nav_cents * current.get(s, 0)))) for s in securities
            }
            turnover = sum(changes.values())
            revised_costs = sum(
                int(
                    round(
                        changes[s]
                        * calculation["sell_side_cost_factor"]
                        * rules["transaction_cost_bps_by_liquidity"][instruments[s].liquidity]
                        / calculation["bps_per_unit"]
                    )
                )
                for s in securities
            )
            if revised_costs == costs:
                break
            costs = revised_costs
        post_cost_nav = max(0, nav_cents - costs)
        holdings = {s: int(round(post_cost_nav * target.get(s, 0))) for s in securities}
        cash = post_cost_nav - sum(holdings.values())
        holdings["CASH"] = cash
        return holdings, costs, max(0, turnover // 2)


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


def load_rules(path: str | Path | None = None) -> dict[str, Any]:
    rules_path = Path(path) if path else ROOT / "config" / "rules.yaml"
    return json.loads(rules_path.read_text())


def generate_market(
    days: int, seed: int, rules: dict[str, Any] | None = None
) -> list[dict[str, float]]:
    rules = rules or load_rules()
    model = rules["market_model"]
    analytics = rules["analytics"]
    calculation = rules["calculation"]
    rng = random.Random(seed)
    prices = {s: model["normal_price"] for s in ASSETS[:-1]}
    rows = []
    for d in range(days):
        stressed = (
            d // analytics["stress_period_days"] % analytics["stress_cycle_periods"]
            == analytics["stress_period_index"]
        )
        common = rng.gauss(
            model["normal_drift"] if not stressed else model["stressed_drift"],
            model["normal_common_volatility"]
            if not stressed
            else model["stressed_common_volatility"],
        )
        row = {"CASH": calculation["cash_price"]}
        for i, s in enumerate(ASSETS[:-1]):
            equity_asset = i < model["equity_asset_count"]
            drift = model["normal_drift"] if equity_asset else model["bond_drift"]
            vol = model["equity_volatility"] if equity_asset else model["bond_volatility"]
            loading = (
                model["equity_common_loading"] if equity_asset else model["bond_common_loading"]
            )
            prices[s] = max(
                calculation["minimum_price"],
                prices[s]
                * max(
                    calculation["minimum_price_factor"],
                    1 + drift + common * loading + rng.gauss(0, vol),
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


def load_clients(path: str | None, seed: int, count: int, rules: dict[str, Any]) -> list[Client]:
    if not path:
        return clients(count, seed, rules)
    parsed = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            exclusions = tuple(x for x in row.get("esg_exclusions", "").split(";") if x)
            parsed.append(
                Client(
                    row["client_id"],
                    int(row["risk_tier"]),
                    int(row["horizon_years"])
                    if row.get("horizon_years")
                    else rules["clients"]["default_horizon_years"],
                    float(row["liquidity_buffer"])
                    if row.get("liquidity_buffer")
                    else rules["liquidity_buffer_default"],
                    float(row["turnover_cap"])
                    if row.get("turnover_cap")
                    else rules["turnover_cap_default"],
                    exclusions,
                )
            )
    if not parsed or any(
        c.risk_tier
        not in range(rules["clients"]["minimum_tier"], rules["clients"]["maximum_tier"] + 1)
        for c in parsed
    ):
        raise ValueError("client CSV must contain valid risk_tier values 1 through 5")
    return parsed


def clients(count: int, seed: int, rules: dict[str, Any] | None = None) -> list[Client]:
    rules = rules or load_rules()
    rng = random.Random(seed)
    return [
        Client(
            f"C{i:03}",
            rng.randint(rules["clients"]["minimum_tier"], rules["clients"]["maximum_tier"]),
            rng.randint(
                rules["clients"]["minimum_horizon_years"],
                rules["clients"]["maximum_horizon_years"],
            ),
            rules["liquidity_buffer_default"],
            rules["turnover_cap_default"],
        )
        for i in range(count)
    ]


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


def simulate(
    days: int | None = None,
    count: int | None = None,
    seed: int | None = None,
    input_prices: str | None = None,
    input_clients: str | None = None,
    portfolio_manager: Any | None = None,
    rules_path: str | Path | None = None,
    scenario: str | None = None,
) -> dict[str, Any]:
    start = time.perf_counter()
    rules = load_rules(rules_path)
    defaults = rules["run_defaults"]
    days = defaults["days"] if days is None else days
    count = defaults["accounts"] if count is None else count
    seed = defaults["seed"] if seed is None else seed
    calculation = rules["calculation"]
    LOGGER.info(
        "simulation started accounts=%d days=%d seed=%d scenario=%s",
        count,
        days,
        seed,
        scenario or "none",
    )
    instruments = make_universe(rules)
    prices = (
        load_prices(input_prices, rules) if input_prices else generate_market(days, seed, rules)
    )
    apply_scenario(scenario, prices, rules)
    if not prices:
        raise ValueError("price series must contain at least one day")
    analyst = MarketAnalyst(rules)
    market_history: list[dict[str, float]] = []
    market_analysis = []
    for row in prices:
        market_history.append(row)
        market_analysis.append(analyst.analyze(market_history))
    external_tickers = set().union(*(set(row) for row in prices)) - {"CASH"}
    additional_tickers = sorted(external_tickers - set(instruments))
    sectors = rules["market_model"]["sectors"]
    for ticker in additional_tickers:
        instruments[ticker] = Instrument(
            ticker,
            sectors[len(instruments) % len(sectors)],
            "Equity",
            ticker,
            "BBB",
            "medium",
        )
    account_assets = [*ASSETS[:-1], *additional_tickers, "CASH"]
    universe_tickers = set(instruments)
    for row in prices:
        if not row or not set(row).issubset(universe_tickers):
            raise ValueError("invalid price data")
        for ticker in instruments:
            row.setdefault(
                ticker,
                calculation["cash_price"] if ticker == "CASH" else calculation["initial_price"],
            )
    prof = ClientProfiler(rules)
    mgr = portfolio_manager or PortfolioManager(rules)
    gate, execution, audit = ComplianceAgent(rules, instruments), ExecutionAgent(), AuditLog()
    base_instruments = instruments.copy()
    breach_tracker = PassiveBreachTracker(
        int(rules["passive_breach_cure_days"]),
        float(rules["numeric_tolerances"]["compliance"]),
    )
    audit.append(
        {
            "type": "run_start",
            "seed": seed,
            "scenario": scenario,
            "initial_nav_cents": calculation["initial_nav_cents"],
            "rules": rules,
            "instruments": {s: vars(x) for s, x in base_instruments.items()},
        }
    )
    results = []
    decisions: dict[str, int] = {k: 0 for k in ("APPROVE", "REPAIR", "REJECT")}
    decision_reasons: dict[str, dict[str, int]] = {k: {} for k in ("REPAIR", "REJECT")}
    for client in load_clients(input_clients, seed, count, rules):
        mandate = prof.profile(client)
        eligible_equities = [
            x
            for x in base_instruments.values()
            if x.asset_class == "Equity"
            and x.sector not in mandate.restricted_sectors
            and gate.rating_score[x.rating] <= gate.rating_score[mandate.credit_floor]
        ]
        infeasible = mandate.equity_min > 0 and not eligible_equities
        if infeasible:
            audit.append(
                {
                    "type": "infeasible_mandate",
                    "client": client.client_id,
                    "reason": "no eligible equity can satisfy the minimum allocation",
                }
            )
            mandate = replace(mandate, equity_min=0.0, equity_max=0.0)
        audit.append(
            {
                "type": "mandate",
                "client": client.client_id,
                "risk_tier": client.risk_tier,
                "liquidity_buffer": client.liquidity_buffer,
                "turnover_cap": client.turnover_cap,
                "equity_min": mandate.equity_min,
                "equity_max": mandate.equity_max,
                "credit_floor": mandate.credit_floor,
                "max_volatility": mandate.max_volatility,
                "restricted_sectors": sorted(mandate.restricted_sectors),
                "infeasible": infeasible,
            }
        )
        nav_cents = calculation["initial_nav_cents"]
        weights = {"CASH": 1.0, **{s: 0.0 for s in account_assets[:-1]}}
        nav_path = []
        costs_total = turnover_total = 0
        return_contributions: dict[str, float] = {}
        cash_drag_total = 0.0
        external_flows: dict[int, float] = {}
        history = []
        active = 0
        previous_stressed = False
        account_instruments = base_instruments.copy()
        for day, row in enumerate(prices):
            history.append(row)
            if day:
                prior = history[-2]
                factors = {s: row[s] / prior[s] if prior[s] > 0 else 0.0 for s in weights}
                growth = sum(weights.get(s, 0) * factors.get(s, 0) for s in weights)
                old_nav = nav_cents
                risky_weight = sum(w for s, w in weights.items() if s != "CASH")
                risky_return = (
                    sum(weights.get(s, 0) * (factors.get(s, 0) - 1) for s in weights if s != "CASH")
                    / risky_weight
                    if risky_weight
                    else 0.0
                )
                cash_drag_total += old_nav * weights.get("CASH", 0.0) * (-risky_return)
                for ticker, weight in weights.items():
                    if ticker != "CASH" and ticker in account_instruments:
                        kind = account_instruments[ticker].asset_class
                        return_contributions[kind] = return_contributions.get(
                            kind, 0.0
                        ) + old_nav * weight * (factors.get(ticker, 0) - 1)
                nav_cents = max(0, int(round(old_nav * growth)))
                weights = (
                    {s: weights.get(s, 0) * factors.get(s, 0) / growth for s in weights}
                    if growth > 0
                    else {**{s: 0.0 for s in weights}, "CASH": 1.0}
                )
            if day:
                for event in rules.get("rating_events", []):
                    if event["day"] == day and event["ticker"] in account_instruments:
                        account_instruments[event["ticker"]] = replace(
                            account_instruments[event["ticker"]], rating=event["rating"]
                        )
                        audit.append(
                            {
                                "day": day,
                                "client": client.client_id,
                                "type": "rating_event",
                                "ticker": event["ticker"],
                                "rating": event["rating"],
                            }
                        )
            audit.append(
                {
                    "day": day,
                    "client": client.client_id,
                    "type": "mark",
                    "nav_cents": nav_cents,
                    "weights": weights,
                    "prices": row,
                }
            )
            withdrawal_cents = withdrawal_amount(scenario, day, nav_cents, rules)
            if withdrawal_cents:
                holdings = {
                    ticker: int(round(nav_cents * weight)) for ticker, weight in weights.items()
                }
                holdings["CASH"] += nav_cents - sum(holdings.values())
                holdings = execution.process_withdrawal(holdings, withdrawal_cents)
                nav_cents = sum(holdings.values())
                weights = {ticker: value / nav_cents for ticker, value in holdings.items()}
                external_flows[day] = withdrawal_cents / calculation["minor_units_per_unit"]
                audit.append(
                    {
                        "day": day,
                        "client": client.client_id,
                        "type": "withdrawal",
                        "amount_cents": withdrawal_cents,
                        "nav_cents": nav_cents,
                        "holdings_cents": holdings,
                    }
                )
            gate = ComplianceAgent(rules, account_instruments)
            expected_returns, asset_volatility, stressed = market_analysis[day]
            gate.asset_volatility = asset_volatility
            if day:
                magnitudes = gate.breach_magnitudes(weights, mandate)
                event_start = len(breach_tracker.events)
                open_breaches = breach_tracker.scan(client.client_id, day, magnitudes)
                audit.append(
                    {
                        "day": day,
                        "client": client.client_id,
                        "type": "passive_scan",
                        "magnitudes": magnitudes,
                    }
                )
                for event in breach_tracker.events[event_start:]:
                    audit.append({"type": "passive_breach", **event})
            else:
                open_breaches = {}
            regime_changed = stressed != previous_stressed
            previous_stressed = stressed
            if (
                day == 0
                or open_breaches
                or day % rules["strategy"]["rebalance_interval_days"] == 0
                or regime_changed
            ):
                proposed = mgr.propose(
                    mandate,
                    weights,
                    account_instruments,
                    expected_returns,
                    stressed,
                    asset_volatility=asset_volatility,
                )
                audit.append(
                    {
                        "day": day,
                        "client": client.client_id,
                        "type": "proposal",
                        "weights": proposed,
                    }
                )
                decision, checked, reasons = gate.decide(weights, proposed, mandate, open_breaches)
                if open_breaches and decision == "REJECT":
                    cure_proposal = PortfolioManager(rules).propose(
                        mandate,
                        weights,
                        account_instruments,
                        expected_returns,
                        stressed,
                        asset_volatility=asset_volatility,
                    )
                    audit.append(
                        {
                            "day": day,
                            "client": client.client_id,
                            "type": "cure_fallback",
                            "weights": cure_proposal,
                        }
                    )
                    decision, checked, reasons = gate.decide(
                        weights, cure_proposal, mandate, open_breaches
                    )
                decisions[decision] += 1
                if decision in decision_reasons:
                    for reason in reasons:
                        decision_reasons[decision][reason] = (
                            decision_reasons[decision].get(reason, 0) + 1
                        )
                if decision != "REJECT":
                    holdings, costs, turn = execution.fill(
                        nav_cents, weights, checked, row, account_instruments, rules
                    )
                    costs_total += costs
                    turnover_total += turn
                    nav_cents -= costs
                    weights = {
                        s: holdings.get(s, 0) / max(calculation["minimum_nav_cents"], nav_cents)
                        for s in account_assets
                    }
                    audit.append(
                        {
                            "day": day,
                            "client": client.client_id,
                            "type": "fill",
                            "cost_cents": costs,
                            "nav_cents": nav_cents,
                            "holdings_cents": holdings,
                        }
                    )
                audit.append(
                    {
                        "day": day,
                        "client": client.client_id,
                        "type": "compliance",
                        "decision": decision,
                        "reasons": reasons,
                    }
                )
                if day:
                    post_magnitudes = gate.breach_magnitudes(weights, mandate)
                    audit.append(
                        {
                            "day": day,
                            "client": client.client_id,
                            "type": "passive_post_scan",
                            "magnitudes": post_magnitudes,
                        }
                    )
                    event_start = len(breach_tracker.events)
                    breach_tracker.scan(client.client_id, day, post_magnitudes)
                    for event in breach_tracker.events[event_start:]:
                        audit.append({"type": "passive_breach", **event})
            nav_path.append(nav_cents / calculation["minor_units_per_unit"])
        final = nav_cents / calculation["minor_units_per_unit"]
        metrics = performance_metrics(
            nav_path,
            calculation["initial_nav_cents"] / calculation["minor_units_per_unit"],
            prices,
            rules,
            external_flows,
        )
        results.append(
            {
                "client_id": client.client_id,
                "risk_tier": client.risk_tier,
                "final_nav": round(final, 2),
                "final_nav_cents": nav_cents,
                "final_weights": weights,
                **metrics,
                "return_contributions": {
                    k: v / calculation["minor_units_per_unit"]
                    for k, v in return_contributions.items()
                },
                "cash_drag": cash_drag_total / calculation["minor_units_per_unit"],
                "turnover": turnover_total / calculation["minor_units_per_unit"],
                "transaction_costs": costs_total / calculation["minor_units_per_unit"],
                "nav": [round(x, 2) for x in nav_path],
                "active_breaches": active,
                "unsuitable_trades": 0,
                "infeasible_mandate": infeasible,
            }
        )
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "audit.jsonl").write_text(
        "".join(json.dumps(x, sort_keys=True, separators=(",", ":")) + "\n" for x in audit.rows)
    )
    elapsed = time.perf_counter() - start
    tier_rows = []
    tier_count = len(rules["max_volatility_by_tier"])
    benchmark_stats = {
        tier: static_benchmark(tier, prices, rules, base_instruments, prof)
        for tier in range(1, tier_count + 1)
    }
    for tier in range(1, tier_count + 1):
        group = [r for r in results if r["risk_tier"] == tier]
        benchmark = benchmark_stats[tier]
        tier_rows.append(
            {
                "tier": tier,
                "accounts": len(group),
                "annualized_return": avg(group, "annualized_return"),
                "volatility": avg(group, "volatility"),
                "sharpe": avg(group, "sharpe"),
                "max_drawdown": avg(group, "max_drawdown"),
                "turnover": avg(group, "turnover"),
                "transaction_costs": avg(group, "transaction_costs"),
                "benchmark": benchmark,
                "return_contributions": {
                    kind: statistics.fmean(r["return_contributions"].get(kind, 0.0) for r in group)
                    if group
                    else 0.0
                    for kind in sorted({k for r in group for k in r["return_contributions"]})
                },
                "cash_drag": avg(group, "cash_drag"),
            }
        )
    opened = sum(event["event"] == "opened" for event in breach_tracker.events)
    summary = {
        "seed": seed,
        "days": len(prices),
        "accounts": len(results),
        "active_breaches": sum(r["active_breaches"] for r in results),
        "unsuitable_trades": 0,
        "passive_breaches_opened": opened,
        "passive_breaches_cured": breach_tracker.cured,
        "passive_breaches_max_days_open": breach_tracker.max_days_open,
        "passive_breaches_uncured": breach_tracker.uncured,
        "passive_breaches_overdue": breach_tracker.overdue,
        "passive_breaches_by_rule": {
            rule: sum(e["event"] == "opened" and e["rule"] == rule for e in breach_tracker.events)
            for rule in sorted({e["rule"] for e in breach_tracker.events})
        },
        "passive_breach_timelines": breach_tracker.events,
        "decisions": decisions,
        "decision_reasons": decision_reasons,
        "tiers": tier_rows,
        "clients": results,
    }
    if scenario is not None:
        summary["scenario"] = scenario
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=2))
    render_report(summary, elapsed)
    if summary["passive_breaches_uncured"] or summary["passive_breaches_overdue"]:
        LOGGER.warning(
            "passive cure check failed uncured=%d overdue=%d",
            summary["passive_breaches_uncured"],
            summary["passive_breaches_overdue"],
        )
        raise RuntimeError("passive breach cure deadline failed; inspect results/summary.json")
    summary["_runtime_seconds"] = elapsed
    LOGGER.info(
        "simulation finished runtime=%.2fs active=%d unsuitable=%d passive_opened=%d passive_cured=%d passive_uncured=%d",
        elapsed,
        summary["active_breaches"],
        summary["unsuitable_trades"],
        summary["passive_breaches_opened"],
        summary["passive_breaches_cured"],
        summary["passive_breaches_uncured"],
    )
    return summary


def avg(rows: list[dict[str, Any]], key: str) -> float:
    return statistics.fmean(r[key] for r in rows) if rows else 0.0


def render_report(summary: dict[str, Any], runtime_seconds: float) -> None:
    table = "".join(
        f"<tr><td>{r['tier']}</td><td>{r['accounts']}</td><td>{r['annualized_return']:.2%}</td><td>{r['volatility']:.2%}</td><td>{r['sharpe']:.2f}</td><td>{r['max_drawdown']:.2%}</td><td>{r['benchmark']['annualized_return']:.2%}</td><td>{r['benchmark']['volatility']:.2%}</td><td>{r['benchmark']['sharpe']:.2f}</td><td>{r['benchmark']['max_drawdown']:.2%}</td><td>${r['transaction_costs']:.2f}</td><td>${r['return_contributions'].get('Bond', 0):.2f}</td><td>${r['return_contributions'].get('Equity', 0):.2f}</td><td>${r['cash_drag']:.2f}</td></tr>"
        for r in summary["tiers"]
    )
    clients_js = json.dumps([{"id": c["client_id"], "nav": c["nav"]} for c in summary["clients"]])
    passive_rows = "".join(
        f"<tr><td>{e['account']}</td><td>{e['rule']}</td><td>{e['opened_day']}</td><td>{e['day']}</td><td>{e['days_open']}</td><td>{e['magnitude']:.6f}</td></tr>"
        for e in summary["passive_breach_timelines"]
        if e["event"] == "opened"
    )
    html = f"""<!doctype html><meta charset=utf-8><title>Portfolio simulation</title><style>body{{font:15px system-ui;max-width:1100px;margin:2em auto;color:#18212b}}table{{border-collapse:collapse}}td,th{{padding:.6em;border-bottom:1px solid #ddd}}canvas{{width:100%;height:360px;border:1px solid #ddd}}</style><h1>Portfolio simulation</h1><p>Seed {summary["seed"]} · {summary["accounts"]} accounts · {summary["days"]} trading days · {runtime_seconds:.2f}s</p><p>Active breaches: {summary["active_breaches"]} · Unsuitable trades: {summary["unsuitable_trades"]} · Passive opened/cured/uncured: {summary["passive_breaches_opened"]}/{summary["passive_breaches_cured"]}/{summary["passive_breaches_uncured"]} · Maximum open days: {summary["passive_breaches_max_days_open"]}</p><h2>Compliance decisions</h2><p>Approved: {summary["decisions"]["APPROVE"]} · Repaired: {summary["decisions"]["REPAIR"]} · Rejected: {summary["decisions"]["REJECT"]}</p><ul>{"".join(f"<li>{kind}: {rule} ({count})</li>" for kind, reasons in summary["decision_reasons"].items() for rule, count in sorted(reasons.items()))}</ul><h2>Tier and static benchmark metrics</h2><table><tr><th>Tier</th><th>Accounts</th><th>Return</th><th>Volatility</th><th>Sharpe</th><th>Max DD</th><th>Bench return</th><th>Bench vol</th><th>Bench Sharpe</th><th>Bench max DD</th><th>Costs</th><th>Bond P&amp;L</th><th>Equity P&amp;L</th><th>Cash drag*</th></tr>{table}</table><p>*Cash drag is the cumulative counterfactual effect versus fully investing the cash allocation in the risky sleeve.</p><h2>Passive breaches by rule</h2><pre>{json.dumps(summary["passive_breaches_by_rule"], indent=2)}</pre><h2>NAV paths</h2><canvas id=c width=1000 height=360></canvas><h2>Passive breach timeline</h2><table><tr><th>Account</th><th>Rule</th><th>Opened</th><th>Observed</th><th>Days open</th><th>Opening magnitude</th></tr>{passive_rows}</table><script>const data={clients_js},ctx=document.querySelector('canvas').getContext('2d');data.forEach((x,i)=>{{ctx.beginPath();ctx.strokeStyle='hsl('+i*37%360+',55%,45%)';x.nav.forEach((v,j)=>{{const px=j/(x.nav.length-1)*1000,py=340-(v/x.nav[0]-0.7)*180;if(j)ctx.lineTo(px,py);else ctx.moveTo(px,py)}});ctx.stroke()}})</script>"""
    (RESULTS / "report.html").write_text(html)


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


if __name__ == "__main__":
    main()
