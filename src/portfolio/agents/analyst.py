from __future__ import annotations

import math
import statistics
from typing import Any

from portfolio.config import load_rules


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
