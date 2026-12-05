from __future__ import annotations

import math

import numpy as np

from portfolio.models import Mandate


class RiskAgent:
    def estimate_volatility(
        self, weights: dict[str, float], tickers: tuple[str, ...], covariance: np.ndarray
    ) -> float:
        if not tickers:
            return 0.0
        vector = np.asarray([weights.get(ticker, 0.0) for ticker in tickers], dtype=float)
        variance = float(vector @ covariance @ vector)
        return math.sqrt(max(variance, 0.0))

    def historical_cvar(self, returns: list[float], tail_fraction: float) -> float:
        if not returns:
            return 0.0
        tail_count = max(1, math.ceil(len(returns) * tail_fraction))
        losses = -np.asarray(returns, dtype=float)
        return float(np.mean(np.partition(losses, -tail_count)[-tail_count:]))

    def current_drawdown(self, values: list[float]) -> float:
        peak = 0.0
        for value in values:
            peak = max(peak, value)
        if not values or peak <= 0:
            return 0.0
        return (peak - values[-1]) / peak

    def equity_target(self, mandate: Mandate, stressed: bool, defensive_blend: float) -> float:
        if stressed:
            return mandate.equity_min + defensive_blend * (mandate.equity_max - mandate.equity_min)
        return (mandate.equity_min + mandate.equity_max) / 2
