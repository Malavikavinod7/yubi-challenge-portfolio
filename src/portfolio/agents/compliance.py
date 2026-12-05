from __future__ import annotations

from typing import Any

import numpy as np

from portfolio.config import load_rules
from portfolio.models import Instrument, Mandate
from portfolio.agents.risk import RiskAgent


class ComplianceAgent:
    def __init__(self, rules: dict[str, Any], instruments: dict[str, Instrument]):
        self.rules, self.instruments = rules, instruments
        self.risk = RiskAgent()
        self.covariance_tickers: tuple[str, ...] = ()
        self.covariance = np.zeros((0, 0))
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
        portfolio_volatility = self.risk.estimate_volatility(
            weights, self.covariance_tickers, self.covariance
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
            if (
                self.risk.estimate_volatility(candidate, self.covariance_tickers, self.covariance)
                > mandate.max_volatility * (1 - margin) + self.tolerance
            ):
                return False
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
