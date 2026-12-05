from __future__ import annotations

from typing import Any

from portfolio.models import Instrument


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
