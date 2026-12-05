from __future__ import annotations

import csv
import random
from typing import Any

from portfolio.config import load_rules
from portfolio.models import Client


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
