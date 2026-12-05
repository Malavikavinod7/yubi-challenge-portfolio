from __future__ import annotations

from dataclasses import dataclass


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
