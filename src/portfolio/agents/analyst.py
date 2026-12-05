from __future__ import annotations

import math
import statistics
from typing import Any

import numpy as np

from portfolio.config import load_rules


class MarketAnalyst:
    def __init__(self, rules: dict[str, Any] | None = None):
        self.rules = rules or load_rules()

    def analyze(
        self, history: list[dict[str, float]]
    ) -> tuple[dict[str, float], dict[str, float], tuple[str, ...], np.ndarray, bool]:
        if len(history) < 2:
            return {}, {}, (), np.zeros((0, 0)), False
        analytics = self.rules["analytics"]
        annualization_days = self.rules["calculation"]["annualization_days"]
        return_window = analytics["return_window_days"]
        sample = history[-analytics["history_days"] :]
        tickers = tuple(sorted(ticker for ticker in sample[-1] if ticker != "CASH"))
        returns = {
            k: [b[k] / a[k] - 1 for a, b in zip(sample, sample[1:]) if a[k] > 0] for k in tickers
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
        covariance = self._covariance(sample, tickers, return_window, annualization_days)
        return (
            means,
            volatility,
            tickers,
            covariance,
            market_vol > analytics["stress_market_volatility"],
        )

    @staticmethod
    def _covariance(
        sample: list[dict[str, float]],
        tickers: tuple[str, ...],
        return_window: int,
        annualization_days: int,
    ) -> np.ndarray:
        ticker_count = len(tickers)
        if len(sample) < return_window + 1 or not ticker_count:
            return np.zeros((ticker_count, ticker_count))
        prices = np.asarray(
            [[row[ticker] for ticker in tickers] for row in sample[-(return_window + 1) :]],
            dtype=float,
        )
        previous, current = prices[:-1], prices[1:]
        returns = (
            np.divide(
                current,
                previous,
                out=np.ones_like(current),
                where=previous > 0,
            )
            - 1
        )
        centered = returns - returns.mean(axis=0)
        empirical = centered.T @ centered / len(returns)
        average_variance = float(np.trace(empirical) / ticker_count)
        target_difference = empirical - average_variance * np.eye(ticker_count)
        delta = float(np.sum(target_difference**2) / ticker_count)
        if delta == 0:
            return empirical * annualization_days
        beta = float(
            np.sum((centered**2).T @ (centered**2) / len(returns) - empirical**2)
            / (ticker_count * len(returns))
        )
        shrinkage = min(max(beta, 0.0), delta) / delta
        shrunk = (1 - shrinkage) * empirical
        shrunk.flat[:: ticker_count + 1] += shrinkage * average_variance
        return shrunk * annualization_days
