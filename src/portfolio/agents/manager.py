from __future__ import annotations

from typing import Any

import numpy as np

from portfolio.config import ASSETS, load_rules
from portfolio.models import Instrument, Mandate
from portfolio.agents.risk import RiskAgent


class PortfolioManager:
    def __init__(self, rules: dict[str, Any] | None = None):
        rules = rules or load_rules()
        self.cost_reserve = float(rules["execution_cost_reserve"])
        self.rules = rules
        self.risk = RiskAgent()
        self.headroom = float(rules["compliance_headroom"])
        self.tolerance = float(rules["numeric_tolerances"]["compliance"])
        self.progress_tolerance = float(rules["numeric_tolerances"]["progress"])
        self.volatility_target_factor = float(rules["strategy"]["volatility_target_factor"])
        self.rating_score = {
            rating: index for index, rating in enumerate(rules["market_model"]["rating_order"])
        }
        optimizer_headroom = rules.get("optimizer_headroom", {})
        self.asset_class_headroom = float(optimizer_headroom["asset_class_band"])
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
        covariance_tickers: tuple[str, ...] = (),
        covariance: np.ndarray | None = None,
    ) -> dict[str, float]:
        equity_target = self.risk.equity_target(
            mandate, stressed, self.rules["strategy"]["stress_equity_target_blend"]
        )
        minimum_equity = mandate.equity_min + self.asset_class_headroom
        maximum_equity = mandate.equity_max - self.asset_class_headroom
        if minimum_equity <= maximum_equity:
            equity_target = min(max(equity_target, minimum_equity), maximum_equity)
        else:
            equity_target = (mandate.equity_min + mandate.equity_max) / 2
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
        covariance = covariance if covariance is not None else np.zeros((0, 0))
        estimated_volatility = self.risk.estimate_volatility(result, covariance_tickers, covariance)
        target_volatility = mandate.max_volatility * self.volatility_target_factor
        if estimated_volatility > target_volatility:
            equity_weight = sum(
                result[s]
                for s in result
                if s in instruments and instruments[s].asset_class == "Equity"
            )
            equity_floor = minimum_equity
            equity_scale = min(1.0, equity_floor / equity_weight) if equity_weight else 0.0
            equity = {
                s: result[s] * equity_scale
                if s in instruments and instruments[s].asset_class == "Equity"
                else 0.0
                for s in result
            }
            defensive = {
                s: result[s] if s in instruments and instruments[s].asset_class != "Equity" else 0.0
                for s in result
            }

            def scaled_defensive(factor: float) -> dict[str, float]:
                candidate = {s: equity[s] + defensive[s] * factor for s in result if s != "CASH"}
                candidate["CASH"] = 1 - sum(candidate.values())
                return candidate

            result = scaled_defensive(0.0)
            if (
                self.risk.estimate_volatility(result, covariance_tickers, covariance)
                <= target_volatility
            ):
                low, high = 0.0, 1.0
                for _ in range(self.rules["strategy"]["bisection_iterations"]):
                    factor = (low + high) / 2
                    candidate = scaled_defensive(factor)
                    if (
                        self.risk.estimate_volatility(candidate, covariance_tickers, covariance)
                        <= target_volatility
                    ):
                        result, low = candidate, factor
                    else:
                        high = factor
        result["CASH"] = 1 - sum(result[s] for s in result if s != "CASH")
        return result
