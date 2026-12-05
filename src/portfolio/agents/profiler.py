from __future__ import annotations

from dataclasses import replace
from typing import Any

from portfolio.models import Client, Mandate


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
