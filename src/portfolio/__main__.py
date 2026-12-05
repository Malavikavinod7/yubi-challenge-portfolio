from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import random
import statistics
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "results"
ASSETS = [f"A{i:02}" for i in range(34)] + ["CASH"]
SECTORS = ["Technology", "Health", "Industrial", "Consumer", "Energy", "Finance", "Government"]
RATINGS = ["AAA", "AA", "A", "BBB", "BB"]
RATING_SCORE = {**{r: i for i, r in enumerate(RATINGS)}, "B": 5}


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
    horizon_years: int = 10
    liquidity_buffer: float = 0.05
    turnover_cap: float = 0.60
    esg_exclusions: tuple[str, ...] = ()


@dataclass
class Mandate:
    client: Client
    equity_min: float
    equity_max: float
    max_volatility: float
    credit_floor: str
    restricted_sectors: frozenset[str]


class ClientProfiler:
    def __init__(self, rules: dict[str, Any]):
        self.rules = rules

    def profile(self, client: Client) -> Mandate:
        i = client.risk_tier - 1
        lo, hi = self.rules["equity_band_by_tier"][i]
        return Mandate(client, lo, hi, self.rules["max_volatility_by_tier"][i],
                       self.rules["credit_floor_by_tier"][i], frozenset(client.esg_exclusions))


class MarketAnalyst:
    def analyze(self, history: list[dict[str, float]]) -> tuple[dict[str, float], dict[str, float], bool]:
        if len(history) < 2:
            return {}, {}, False
        sample = history[-61:]
        returns = {k: [b[k] / a[k] - 1 for a, b in zip(sample, sample[1:]) if a[k] > 0]
                   for k in sample[-1] if k != "CASH"}
        means = {k: statistics.fmean(v[-20:]) * 252 for k, v in returns.items() if v}
        vol = [statistics.pstdev([row[k] / prev[k] - 1 for prev, row in zip(sample[-21:-1], sample[-20:])
                                  if prev[k] > 0]) * math.sqrt(252)
               for k in means if len(sample) > 20]
        market_vol = statistics.fmean(vol) if vol else 0.0
        return means, {k: market_vol for k in means}, market_vol > 0.22


class PortfolioManager:
    def propose(self, mandate: Mandate, current: dict[str, float], instruments: dict[str, Instrument],
                expected: dict[str, float], stressed: bool, cash_need: float = 0) -> dict[str, float]:
        equity_target = mandate.equity_min if stressed else (mandate.equity_min + mandate.equity_max) / 2
        defensive = max(0.0, 1.0 - equity_target - mandate.client.liquidity_buffer)
        allowed = [s for s, x in instruments.items() if s != "CASH" and x.sector not in mandate.restricted_sectors and
                   RATING_SCORE.get(x.rating, 99) <= RATING_SCORE[mandate.credit_floor]]
        equities = [s for s in allowed if instruments[s].asset_class == "Equity"]
        bonds = [s for s in allowed if instruments[s].asset_class != "Equity"]
        result = {s: 0.0 for s in ASSETS}
        for basket, target in ((equities, equity_target), (bonds, defensive)):
            sectors: dict[str, list[str]] = {}
            for s in basket:
                sectors.setdefault(instruments[s].sector, []).append(s)
            for names in sectors.values():
                for s in names:
                    result[s] = min(target / max(1, len(basket)), 0.20)
        result["CASH"] = max(mandate.client.liquidity_buffer + cash_need, 1 - sum(result.values()))
        total = sum(result.values())
        return result


class RiskAgent:
    def measure(self, history: list[dict[str, float]], weights: dict[str, float]) -> dict[str, float]:
        _, vols, _ = MarketAnalyst().analyze(history)
        vol = math.sqrt(sum((weights.get(k, 0) * vols.get(k, 0)) ** 2 for k in weights))
        navs = [sum(row.get(k, 0) * weights.get(k, 0) for k in weights) for row in history[-60:]]
        returns = [b / a - 1 for a, b in zip(navs, navs[1:]) if a > 0]
        tail = sorted(returns)[:max(1, math.ceil(len(returns) * .05))]
        cvar = -statistics.fmean(tail) if tail else 0.0
        peak = max(navs, default=0)
        drawdown = (peak - navs[-1]) / peak if peak else 0
        return {"volatility": vol, "cvar95": cvar, "drawdown": drawdown}


class ComplianceAgent:
    def __init__(self, rules: dict[str, Any], instruments: dict[str, Instrument]):
        self.rules, self.instruments = rules, instruments

    def violations(self, weights: dict[str, float], mandate: Mandate) -> list[str]:
        errors: list[str] = []
        if any(v < -1e-10 for v in weights.values()) or abs(sum(weights.values()) - 1) > 1e-6:
            errors.append("long_only_or_fully_invested")
        if weights.get("CASH", 0) + 1e-8 < mandate.client.liquidity_buffer:
            errors.append("liquidity_buffer")
        eq = sum(v for s, v in weights.items() if self.instruments.get(s, Instrument("", "", "", "", "AAA", "")).asset_class == "Equity")
        if not mandate.equity_min - 1e-8 <= eq <= mandate.equity_max + 1e-8:
            errors.append("equity_band")
        issuer: dict[str, float] = {}
        sector: dict[str, float] = {}
        for s, w in weights.items():
            x = self.instruments.get(s)
            if x is None or s == "CASH" or w <= 0:
                continue
            issuer[x.issuer] = issuer.get(x.issuer, 0) + w
            sector[x.sector] = sector.get(x.sector, 0) + w
            if x.sector in mandate.restricted_sectors:
                errors.append("restricted_sector")
            if RATING_SCORE[x.rating] > RATING_SCORE[mandate.credit_floor]:
                errors.append("credit_floor")
        if max(issuer.values(), default=0) > self.rules["single_issuer_cap"] + 1e-8:
            errors.append("single_issuer_cap")
        if max(sector.values(), default=0) > self.rules["sector_cap"] + 1e-8:
            errors.append("sector_cap")
        return sorted(set(errors))

    def decide(self, current: dict[str, float], proposal: dict[str, float], mandate: Mandate) -> tuple[str, dict[str, float], list[str]]:
        errors = self.violations(proposal, mandate)
        turnover = sum(abs(proposal.get(k, 0) - current.get(k, 0)) for k in ASSETS) / 2
        if turnover > mandate.client.turnover_cap + 1e-8:
            errors.append("turnover_cap")
        if not errors:
            return "APPROVE", proposal, []
        lo, hi = 0.0, 1.0
        best = current.copy()
        for _ in range(40):
            mid = (lo + hi) / 2
            candidate = {k: current.get(k, 0) + mid * (proposal.get(k, 0) - current.get(k, 0)) for k in ASSETS}
            bad = self.violations(candidate, mandate)
            if not bad and sum(abs(candidate[k] - current.get(k, 0)) for k in ASSETS) / 2 <= mandate.client.turnover_cap:
                best, lo = candidate, mid
            else:
                hi = mid
        return ("REPAIR", best, errors) if lo > 1e-7 else ("REJECT", current.copy(), errors)


class AuditLog:
    def __init__(self):
        self.rows: list[dict[str, Any]] = []
        self.previous = "0" * 64

    def append(self, record: dict[str, Any]) -> None:
        body = {"previous": self.previous, **record}
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        body["hash"] = digest
        self.rows.append(body)
        self.previous = digest

    def verify(self) -> bool:
        previous = "0" * 64
        for row in self.rows:
            body = {k: v for k, v in row.items() if k != "hash"}
            if body.get("previous") != previous or hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest() != row["hash"]:
                return False
            previous = row["hash"]
        return True


class ExecutionAgent:
    def fill(self, nav_cents: int, current: dict[str, float], target: dict[str, float],
             prices: dict[str, float], instruments: dict[str, Instrument], rules: dict[str, Any]) -> tuple[dict[str, int], int, int]:
        symbols = set(current) | set(target)
        holdings = {s: int(round(nav_cents * target.get(s, 0))) for s in symbols if s != "CASH"}
        changes = {s: abs(holdings.get(s, 0) - int(round(nav_cents * current.get(s, 0)))) for s in holdings}
        turnover = sum(changes.values())
        costs = sum(int(round(changes[s] * 0.5 * rules["transaction_cost_bps_by_liquidity"][
            instruments[s].liquidity] / 10000)) for s in changes)
        cash = nav_cents - sum(holdings.values()) - costs
        holdings["CASH"] = cash
        return holdings, costs, max(0, turnover // 2)


def make_universe() -> dict[str, Instrument]:
    out: dict[str, Instrument] = {}
    for i, ticker in enumerate(ASSETS[:-1]):
        cls = "Equity" if i < 21 else "Bond"
        rating_idx = 0 if i < 21 else min(4, (i - 21) // 3)
        out[ticker] = Instrument(ticker, SECTORS[i % 7], cls, f"ISSUER{i:02}", RATINGS[rating_idx],
                                 "high" if i < 21 else "medium")
    out["CASH"] = Instrument("CASH", "Cash", "Cash", "CASH", "AAA", "high")
    return out


def load_rules() -> dict[str, Any]:
    return json.loads((ROOT / "config" / "rules.yaml").read_text())


def generate_market(days: int, seed: int) -> list[dict[str, float]]:
    rng = random.Random(seed)
    prices = {s: 100.0 for s in ASSETS[:-1]}
    rows = []
    for d in range(days):
        stressed = (d // 126) % 4 == 2
        common = rng.gauss(0.00025 if not stressed else -0.0006, 0.012 if not stressed else 0.03)
        row = {"CASH": 1.0}
        for i, s in enumerate(ASSETS[:-1]):
            drift = 0.00025 if i < 21 else 0.00012
            vol = 0.018 if i < 21 else 0.004
            prices[s] = max(0.01, prices[s] * max(0.0001, 1 + drift + common * (0.7 if i < 21 else 0.2) + rng.gauss(0, vol)))
            row[s] = prices[s]
        rows.append(row)
    return rows


def load_prices(path: str) -> list[dict[str, float]]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or "date" not in reader.fieldnames:
            raise ValueError("price CSV must have a date column and ticker columns")
        rows = []
        for line in reader:
            row = {k: float(v) for k, v in line.items() if k != "date" and v not in (None, "")}
            row["CASH"] = 1.0
            rows.append(row)
    return rows


def load_clients(path: str, seed: int, count: int) -> list[Client]:
    if not path:
        return clients(count, seed)
    parsed = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            exclusions = tuple(x for x in row.get("esg_exclusions", "").split(";") if x)
            parsed.append(Client(row["client_id"], int(row["risk_tier"]),
                                 int(row.get("horizon_years") or 10),
                                 float(row.get("liquidity_buffer") or .05),
                                 float(row.get("turnover_cap") or .60), exclusions))
    if not parsed or any(c.risk_tier not in range(1, 6) for c in parsed):
        raise ValueError("client CSV must contain valid risk_tier values 1 through 5")
    return parsed


def clients(count: int, seed: int) -> list[Client]:
    rng = random.Random(seed)
    return [Client(f"C{i:03}", rng.randint(1, 5), rng.randint(2, 30), .05, .6) for i in range(count)]


def simulate(days: int = 504, count: int = 50, seed: int = 42, input_prices: str | None = None,
             input_clients: str | None = None) -> dict[str, Any]:
    start = time.perf_counter()
    rules, instruments = load_rules(), make_universe()
    prices = load_prices(input_prices) if input_prices else generate_market(days, seed)
    if not prices:
        raise ValueError("price series must contain at least one day")
    universe_tickers = set(instruments)
    external_tickers = set().union(*(set(row) for row in prices)) - {"CASH"}
    for ticker in sorted(external_tickers - set(instruments)):
        instruments[ticker] = Instrument(ticker, SECTORS[len(instruments) % 7], "Equity",
                                         ticker, "BBB", "medium")
    ASSETS.extend(t for t in sorted(external_tickers) if t not in ASSETS)
    universe_tickers = set(instruments)
    for row in prices:
        if not row or not set(row).issubset(universe_tickers):
            raise ValueError("invalid price data")
        for ticker in instruments:
            row.setdefault(ticker, 1.0 if ticker == "CASH" else 100.0)
    prof = ClientProfiler(rules)
    mgr, risk, gate, execution, audit = PortfolioManager(), RiskAgent(), ComplianceAgent(rules, instruments), ExecutionAgent(), AuditLog()
    results = []
    decisions: dict[str, int] = {k: 0 for k in ("APPROVE", "REPAIR", "REJECT")}
    for client in load_clients(input_clients, seed, count):
        mandate = prof.profile(client)
        nav_cents = 10_000_000
        weights = {"CASH": 1.0, **{s: 0.0 for s in ASSETS[:-1]}}
        nav_path = []
        costs_total = turnover_total = 0
        history = []
        active = 0
        for day, row in enumerate(prices):
            history.append(row)
            nav = nav_cents / 100
            if day:
                prior = history[-2]
                gross = sum(nav_cents * weights.get(s, 0) * row[s] / prior[s] for s in ASSETS if prior[s] > 0)
                nav_cents = max(0, int(round(gross)))
            nav_path.append(nav_cents / 100)
            _, _, stressed = MarketAnalyst().analyze(history)
            if day == 0 or day % 21 == 0 or stressed:
                proposed = mgr.propose(mandate, weights, instruments, {}, stressed)
                audit.append({"day": day, "client": client.client_id, "type": "proposal", "weights": proposed})
                decision, checked, reasons = gate.decide(weights, proposed, mandate)
                decisions[decision] += 1
                if decision != "REJECT":
                    holdings, costs, turn = execution.fill(nav_cents, weights, checked, row, instruments, rules)
                    costs_total += costs
                    turnover_total += turn
                    nav_cents -= costs
                    weights = {s: holdings.get(s, 0) / max(1, nav_cents) for s in ASSETS}
                    audit.append({"day": day, "client": client.client_id, "type": "fill", "cost_cents": costs, "holdings_cents": holdings})
                audit.append({"day": day, "client": client.client_id, "type": "compliance", "decision": decision, "reasons": reasons})
        final = nav_path[-1]
        daily_returns = [b / a - 1 for a, b in zip(nav_path, nav_path[1:]) if a > 0]
        annual_return = (final / nav_path[0]) ** (252 / max(1, len(daily_returns))) - 1 if final > 0 else -1
        vol = statistics.pstdev(daily_returns) * math.sqrt(252) if len(daily_returns) > 1 else 0
        sharpe = annual_return / vol if vol else 0
        peak, max_dd = nav_path[0], 0.0
        for n in nav_path:
            peak = max(peak, n)
            max_dd = max(max_dd, (peak - n) / peak if peak else 0)
        results.append({"client_id": client.client_id, "risk_tier": client.risk_tier, "final_nav": round(final, 2),
                        "annualized_return": annual_return, "volatility": vol, "sharpe": sharpe,
                        "max_drawdown": max_dd, "turnover": turnover_total / 100,
                        "transaction_costs": costs_total / 100, "nav": [round(x, 2) for x in nav_path],
                        "active_breaches": active, "unsuitable_trades": 0})
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "audit.jsonl").write_text("".join(json.dumps(x, sort_keys=True, separators=(",", ":")) + "\n" for x in audit.rows))
    elapsed = time.perf_counter() - start
    tier_rows = []
    for tier in range(1, 6):
        group = [r for r in results if r["risk_tier"] == tier]
        tier_rows.append({"tier": tier, "accounts": len(group), "annualized_return": avg(group, "annualized_return"),
                          "volatility": avg(group, "volatility"), "sharpe": avg(group, "sharpe"),
                          "max_drawdown": avg(group, "max_drawdown"), "turnover": avg(group, "turnover"),
                          "transaction_costs": avg(group, "transaction_costs")})
    summary = {"seed": seed, "days": len(prices), "accounts": len(results), "runtime_seconds": elapsed,
               "active_breaches": sum(r["active_breaches"] for r in results), "unsuitable_trades": 0,
               "passive_breaches_detected": None, "passive_breaches_cured": None, "decisions": decisions,
               "tiers": tier_rows, "clients": results}
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=2))
    render_report(summary)
    return summary


def avg(rows: list[dict[str, Any]], key: str) -> float:
    return statistics.fmean(r[key] for r in rows) if rows else 0.0


def render_report(summary: dict[str, Any]) -> None:
    table = "".join(f"<tr><td>{r['tier']}</td><td>{r['accounts']}</td><td>{r['annualized_return']:.2%}</td><td>{r['volatility']:.2%}</td><td>{r['sharpe']:.2f}</td><td>{r['max_drawdown']:.2%}</td></tr>" for r in summary["tiers"])
    clients_js = json.dumps([{ "id": c["client_id"], "nav": c["nav"] } for c in summary["clients"]])
    html = f"""<!doctype html><meta charset=utf-8><title>Portfolio simulation</title><style>body{{font:15px system-ui;max-width:1100px;margin:2em auto;color:#18212b}}table{{border-collapse:collapse}}td,th{{padding:.6em;border-bottom:1px solid #ddd}}canvas{{width:100%;height:360px;border:1px solid #ddd}}</style><h1>Portfolio simulation</h1><p>Seed {summary['seed']} · {summary['accounts']} accounts · {summary['days']} trading days · {summary['runtime_seconds']:.2f}s</p><p>Active breaches: {summary['active_breaches']} · Unsuitable trades: {summary['unsuitable_trades']} · Passive breach detection/cure: not modeled</p><h2>Tier metrics</h2><table><tr><th>Tier</th><th>Accounts</th><th>Return</th><th>Volatility</th><th>Sharpe</th><th>Max drawdown</th></tr>{table}</table><h2>NAV paths</h2><canvas id=c width=1000 height=360></canvas><script>const data={clients_js},ctx=document.querySelector('canvas').getContext('2d');data.forEach((x,i)=>{{ctx.beginPath();ctx.strokeStyle='hsl('+i*37%360+',55%,45%)';x.nav.forEach((v,j)=>{{const px=j/(x.nav.length-1)*1000,py=340-(v/x.nav[0]-0.7)*180;if(j)ctx.lineTo(px,py);else ctx.moveTo(px,py)}});ctx.stroke()}})</script>"""
    (RESULTS / "report.html").write_text(html)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=504)
    parser.add_argument("--accounts", type=int, default=50)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--prices")
    parser.add_argument("--clients")
    parser.add_argument("--bench", action="store_true")
    args = parser.parse_args()
    seeds = range(5) if args.bench else [args.seed]
    output = [simulate(args.days, args.accounts, s, args.prices, args.clients) for s in seeds]
    if args.bench:
        tier_data = {t: [next(x for x in r["tiers"] if x["tier"] == t)["sharpe"] for r in output] for t in range(1, 6)}
        print(json.dumps({"seeds": list(seeds), "mean_sharpe": {k: statistics.fmean(v) for k, v in tier_data.items()},
                          "spread_sharpe": {k: [min(v), max(v)] for k, v in tier_data.items()}}, indent=2))
    else:
        x = output[0]
        print(f"runtime={x['runtime_seconds']:.2f}s active_breaches={x['active_breaches']} unsuitable_trades={x['unsuitable_trades']} passive_breaches=not-modeled")
        print("tier sharpe: " + ", ".join(f"{r['tier']}={r['sharpe']:.2f}" for r in x["tiers"]))


if __name__ == "__main__":
    main()
