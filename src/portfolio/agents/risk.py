from __future__ import annotations

import math


class RiskAgent:
    def estimate_volatility(
        self, weights: dict[str, float], asset_volatility: dict[str, float]
    ) -> float:
        return math.sqrt(
            sum(
                (weights.get(ticker, 0) * asset_volatility.get(ticker, 0)) ** 2
                for ticker in weights
            )
        )
