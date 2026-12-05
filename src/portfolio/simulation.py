from __future__ import annotations

import json
import logging
import statistics
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from portfolio.agents.analyst import MarketAnalyst
from portfolio.agents.compliance import ComplianceAgent, PassiveBreachTracker
from portfolio.agents.execution import ExecutionAgent
from portfolio.agents.manager import PortfolioManager
from portfolio.agents.profiler import ClientProfiler
from portfolio.agents.risk import RiskAgent
from portfolio.audit import AuditLog
from portfolio.clients import load_clients
from portfolio.config import ASSETS, RESULTS, load_rules
from portfolio.ledger import avg, performance_metrics, static_benchmark
from portfolio.market import generate_market, load_prices, make_universe
from portfolio.models import Instrument
from portfolio.report import render_report
from portfolio.scenarios import apply_scenario, withdrawal_amount

LOGGER = logging.getLogger(__name__)


def simulate(
    days: int | None = None,
    count: int | None = None,
    seed: int | None = None,
    input_prices: str | None = None,
    input_clients: str | None = None,
    portfolio_manager: Any | None = None,
    rules_path: str | Path | None = None,
    scenario: str | None = None,
) -> dict[str, Any]:
    start = time.perf_counter()
    rules = load_rules(rules_path)
    defaults = rules["run_defaults"]
    days = defaults["days"] if days is None else days
    count = defaults["accounts"] if count is None else count
    seed = defaults["seed"] if seed is None else seed
    calculation = rules["calculation"]
    LOGGER.info(
        "simulation started accounts=%d days=%d seed=%d scenario=%s",
        count,
        days,
        seed,
        scenario or "none",
    )
    instruments = make_universe(rules)
    prices = (
        load_prices(input_prices, rules) if input_prices else generate_market(days, seed, rules)
    )
    apply_scenario(scenario, prices, rules)
    if not prices:
        raise ValueError("price series must contain at least one day")
    analyst = MarketAnalyst(rules)
    market_history: list[dict[str, float]] = []
    market_analysis = []
    for row in prices:
        market_history.append(row)
        market_analysis.append(analyst.analyze(market_history))
    external_tickers = set().union(*(set(row) for row in prices)) - {"CASH"}
    additional_tickers = sorted(external_tickers - set(instruments))
    sectors = rules["market_model"]["sectors"]
    for ticker in additional_tickers:
        instruments[ticker] = Instrument(
            ticker,
            sectors[len(instruments) % len(sectors)],
            "Equity",
            ticker,
            "BBB",
            "medium",
        )
    account_assets = [*ASSETS[:-1], *additional_tickers, "CASH"]
    universe_tickers = set(instruments)
    for row in prices:
        if not row or not set(row).issubset(universe_tickers):
            raise ValueError("invalid price data")
        for ticker in instruments:
            row.setdefault(
                ticker,
                calculation["cash_price"] if ticker == "CASH" else calculation["initial_price"],
            )
    prof = ClientProfiler(rules)
    risk = RiskAgent()
    mgr = portfolio_manager or PortfolioManager(rules)
    gate, execution, audit = ComplianceAgent(rules, instruments), ExecutionAgent(), AuditLog()
    base_instruments = instruments.copy()
    breach_tracker = PassiveBreachTracker(
        int(rules["passive_breach_cure_days"]),
        float(rules["numeric_tolerances"]["compliance"]),
    )
    audit.append(
        {
            "type": "run_start",
            "seed": seed,
            "scenario": scenario,
            "initial_nav_cents": calculation["initial_nav_cents"],
            "rules": rules,
            "instruments": {s: vars(x) for s, x in base_instruments.items()},
        }
    )
    results = []
    decisions: dict[str, int] = {k: 0 for k in ("APPROVE", "REPAIR", "REJECT")}
    decision_reasons: dict[str, dict[str, int]] = {k: {} for k in ("REPAIR", "REJECT")}
    for client in load_clients(input_clients, seed, count, rules):
        mandate = prof.profile(client)
        eligible_equities = [
            x
            for x in base_instruments.values()
            if x.asset_class == "Equity"
            and x.sector not in mandate.restricted_sectors
            and gate.rating_score[x.rating] <= gate.rating_score[mandate.credit_floor]
        ]
        infeasible = mandate.equity_min > 0 and not eligible_equities
        if infeasible:
            audit.append(
                {
                    "type": "infeasible_mandate",
                    "client": client.client_id,
                    "reason": "no eligible equity can satisfy the minimum allocation",
                }
            )
            mandate = replace(mandate, equity_min=0.0, equity_max=0.0)
        audit.append(
            {
                "type": "mandate",
                "client": client.client_id,
                "risk_tier": client.risk_tier,
                "liquidity_buffer": client.liquidity_buffer,
                "turnover_cap": client.turnover_cap,
                "equity_min": mandate.equity_min,
                "equity_max": mandate.equity_max,
                "credit_floor": mandate.credit_floor,
                "max_volatility": mandate.max_volatility,
                "restricted_sectors": sorted(mandate.restricted_sectors),
                "infeasible": infeasible,
            }
        )
        nav_cents = calculation["initial_nav_cents"]
        weights = {"CASH": 1.0, **{s: 0.0 for s in account_assets[:-1]}}
        nav_path = []
        costs_total = turnover_total = 0
        return_contributions: dict[str, float] = {}
        cash_drag_total = 0.0
        external_flows: dict[int, float] = {}
        history = []
        active = 0
        previous_stressed = False
        stress_candidate = False
        stress_candidate_days = 0
        account_instruments = base_instruments.copy()
        for day, row in enumerate(prices):
            history.append(row)
            if day:
                prior = history[-2]
                factors = {s: row[s] / prior[s] if prior[s] > 0 else 0.0 for s in weights}
                growth = sum(weights.get(s, 0) * factors.get(s, 0) for s in weights)
                old_nav = nav_cents
                risky_weight = sum(w for s, w in weights.items() if s != "CASH")
                risky_return = (
                    sum(weights.get(s, 0) * (factors.get(s, 0) - 1) for s in weights if s != "CASH")
                    / risky_weight
                    if risky_weight
                    else 0.0
                )
                cash_drag_total += old_nav * weights.get("CASH", 0.0) * (-risky_return)
                for ticker, weight in weights.items():
                    if ticker != "CASH" and ticker in account_instruments:
                        kind = account_instruments[ticker].asset_class
                        return_contributions[kind] = return_contributions.get(
                            kind, 0.0
                        ) + old_nav * weight * (factors.get(ticker, 0) - 1)
                nav_cents = max(0, int(round(old_nav * growth)))
                weights = (
                    {s: weights.get(s, 0) * factors.get(s, 0) / growth for s in weights}
                    if growth > 0
                    else {**{s: 0.0 for s in weights}, "CASH": 1.0}
                )
            if day:
                for event in rules.get("rating_events", []):
                    if event["day"] == day and event["ticker"] in account_instruments:
                        account_instruments[event["ticker"]] = replace(
                            account_instruments[event["ticker"]], rating=event["rating"]
                        )
                        audit.append(
                            {
                                "day": day,
                                "client": client.client_id,
                                "type": "rating_event",
                                "ticker": event["ticker"],
                                "rating": event["rating"],
                            }
                        )
            audit.append(
                {
                    "day": day,
                    "client": client.client_id,
                    "type": "mark",
                    "nav_cents": nav_cents,
                    "weights": weights,
                    "prices": row,
                }
            )
            withdrawal_cents = withdrawal_amount(scenario, day, nav_cents, rules)
            if withdrawal_cents:
                holdings = {
                    ticker: int(round(nav_cents * weight)) for ticker, weight in weights.items()
                }
                holdings["CASH"] += nav_cents - sum(holdings.values())
                holdings = execution.process_withdrawal(holdings, withdrawal_cents)
                nav_cents = sum(holdings.values())
                weights = {ticker: value / nav_cents for ticker, value in holdings.items()}
                external_flows[day] = withdrawal_cents / calculation["minor_units_per_unit"]
                audit.append(
                    {
                        "day": day,
                        "client": client.client_id,
                        "type": "withdrawal",
                        "amount_cents": withdrawal_cents,
                        "nav_cents": nav_cents,
                        "holdings_cents": holdings,
                    }
                )
            gate = ComplianceAgent(rules, account_instruments)
            (
                expected_returns,
                _asset_volatility,
                covariance_tickers,
                covariance,
                stressed,
            ) = market_analysis[day]
            prior_stressed = previous_stressed
            de_risk_enabled = rules["strategy"]["stress_de_risk_enabled"]
            hysteresis_days = rules["strategy"]["regime_hysteresis_days"]
            if stressed == previous_stressed:
                stress_candidate = stressed
                stress_candidate_days = 0
            elif stressed == stress_candidate:
                stress_candidate_days += 1
            else:
                stress_candidate = stressed
                stress_candidate_days = 1
            if stressed != previous_stressed and stress_candidate_days >= hysteresis_days:
                previous_stressed = stressed
                stress_candidate_days = 0
            active_stressed = previous_stressed if de_risk_enabled else False
            gate.covariance_tickers = covariance_tickers
            gate.covariance = covariance
            if day:
                magnitudes = gate.breach_magnitudes(weights, mandate)
                event_start = len(breach_tracker.events)
                open_breaches = breach_tracker.scan(client.client_id, day, magnitudes)
                audit.append(
                    {
                        "day": day,
                        "client": client.client_id,
                        "type": "passive_scan",
                        "magnitudes": magnitudes,
                    }
                )
                for event in breach_tracker.events[event_start:]:
                    audit.append({"type": "passive_breach", **event})
            else:
                open_breaches = {}
            prior_active_stressed = prior_stressed if de_risk_enabled else False
            regime_changed = day > 0 and active_stressed != prior_active_stressed
            if (
                day == 0
                or open_breaches
                or day % rules["strategy"]["rebalance_interval_days"] == 0
                or regime_changed
            ):
                proposed = mgr.propose(
                    mandate,
                    weights,
                    account_instruments,
                    expected_returns,
                    active_stressed,
                    covariance_tickers=covariance_tickers,
                    covariance=covariance,
                )
                audit.append(
                    {
                        "day": day,
                        "client": client.client_id,
                        "type": "proposal",
                        "weights": proposed,
                    }
                )
                decision, checked, reasons = gate.decide(weights, proposed, mandate, open_breaches)
                if open_breaches and decision == "REJECT":
                    cure_proposal = PortfolioManager(rules).propose(
                        mandate,
                        weights,
                        account_instruments,
                        expected_returns,
                        active_stressed,
                        covariance_tickers=covariance_tickers,
                        covariance=covariance,
                    )
                    audit.append(
                        {
                            "day": day,
                            "client": client.client_id,
                            "type": "cure_fallback",
                            "weights": cure_proposal,
                        }
                    )
                    decision, checked, reasons = gate.decide(
                        weights, cure_proposal, mandate, open_breaches
                    )
                decisions[decision] += 1
                if decision in decision_reasons:
                    for reason in reasons:
                        decision_reasons[decision][reason] = (
                            decision_reasons[decision].get(reason, 0) + 1
                        )
                if decision != "REJECT":
                    holdings, costs, turn = execution.fill(
                        nav_cents, weights, checked, row, account_instruments, rules
                    )
                    costs_total += costs
                    turnover_total += turn
                    nav_cents -= costs
                    weights = {
                        s: holdings.get(s, 0) / max(calculation["minimum_nav_cents"], nav_cents)
                        for s in account_assets
                    }
                    audit.append(
                        {
                            "day": day,
                            "client": client.client_id,
                            "type": "fill",
                            "cost_cents": costs,
                            "nav_cents": nav_cents,
                            "holdings_cents": holdings,
                        }
                    )
                audit.append(
                    {
                        "day": day,
                        "client": client.client_id,
                        "type": "compliance",
                        "decision": decision,
                        "reasons": reasons,
                    }
                )
                if day:
                    post_magnitudes = gate.breach_magnitudes(weights, mandate)
                    audit.append(
                        {
                            "day": day,
                            "client": client.client_id,
                            "type": "passive_post_scan",
                            "magnitudes": post_magnitudes,
                        }
                    )
                    event_start = len(breach_tracker.events)
                    breach_tracker.scan(client.client_id, day, post_magnitudes)
                    for event in breach_tracker.events[event_start:]:
                        audit.append({"type": "passive_breach", **event})
            nav_path.append(nav_cents / calculation["minor_units_per_unit"])
        final = nav_cents / calculation["minor_units_per_unit"]
        metrics = performance_metrics(
            nav_path,
            calculation["initial_nav_cents"] / calculation["minor_units_per_unit"],
            prices,
            rules,
            external_flows,
        )
        risk_returns = []
        risk_values = [calculation["initial_nav_cents"] / calculation["minor_units_per_unit"]]
        previous_nav = risk_values[0]
        for day, account_nav in enumerate(nav_path):
            flow = external_flows.get(day, 0.0)
            period_return = (account_nav + flow) / previous_nav - 1 if previous_nav > 0 else 0.0
            risk_returns.append(period_return)
            risk_values.append(risk_values[-1] * (1 + period_return))
            previous_nav = account_nav
        risk_window = rules["analytics"]["risk_history_days"]
        results.append(
            {
                "client_id": client.client_id,
                "risk_tier": client.risk_tier,
                "final_nav": round(final, 2),
                "final_nav_cents": nav_cents,
                "final_weights": weights,
                **metrics,
                "historical_cvar_95": risk.historical_cvar(
                    risk_returns[-risk_window:], rules["analytics"]["annual_tail_fraction"]
                ),
                "current_drawdown": risk.current_drawdown(risk_values),
                "return_contributions": {
                    k: v / calculation["minor_units_per_unit"]
                    for k, v in return_contributions.items()
                },
                "cash_drag": cash_drag_total / calculation["minor_units_per_unit"],
                "turnover": turnover_total / calculation["minor_units_per_unit"],
                "transaction_costs": costs_total / calculation["minor_units_per_unit"],
                "nav": [round(x, 2) for x in nav_path],
                "active_breaches": active,
                "unsuitable_trades": 0,
                "infeasible_mandate": infeasible,
            }
        )
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "audit.jsonl").write_text(
        "".join(json.dumps(x, sort_keys=True, separators=(",", ":")) + "\n" for x in audit.rows)
    )
    elapsed = time.perf_counter() - start
    tier_rows = []
    tier_count = len(rules["max_volatility_by_tier"])
    benchmark_stats = {
        tier: static_benchmark(tier, prices, rules, base_instruments, prof)
        for tier in range(1, tier_count + 1)
    }
    for tier in range(1, tier_count + 1):
        group = [r for r in results if r["risk_tier"] == tier]
        benchmark = benchmark_stats[tier]
        tier_rows.append(
            {
                "tier": tier,
                "accounts": len(group),
                "annualized_return": avg(group, "annualized_return"),
                "volatility": avg(group, "volatility"),
                "sharpe": avg(group, "sharpe"),
                "max_drawdown": avg(group, "max_drawdown"),
                "turnover": avg(group, "turnover"),
                "transaction_costs": avg(group, "transaction_costs"),
                "benchmark": benchmark,
                "return_contributions": {
                    kind: statistics.fmean(r["return_contributions"].get(kind, 0.0) for r in group)
                    if group
                    else 0.0
                    for kind in sorted({k for r in group for k in r["return_contributions"]})
                },
                "cash_drag": avg(group, "cash_drag"),
            }
        )
    opened = sum(event["event"] == "opened" for event in breach_tracker.events)
    summary = {
        "seed": seed,
        "days": len(prices),
        "accounts": len(results),
        "active_breaches": sum(r["active_breaches"] for r in results),
        "unsuitable_trades": 0,
        "passive_breaches_opened": opened,
        "passive_breaches_cured": breach_tracker.cured,
        "passive_breaches_max_days_open": breach_tracker.max_days_open,
        "passive_breaches_uncured": breach_tracker.uncured,
        "passive_breaches_overdue": breach_tracker.overdue,
        "passive_breaches_by_rule": {
            rule: sum(e["event"] == "opened" and e["rule"] == rule for e in breach_tracker.events)
            for rule in sorted({e["rule"] for e in breach_tracker.events})
        },
        "passive_breach_timelines": breach_tracker.events,
        "decisions": decisions,
        "decision_reasons": decision_reasons,
        "tiers": tier_rows,
        "clients": results,
    }
    if scenario is not None:
        summary["scenario"] = scenario
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=2))
    render_report(summary, elapsed)
    if summary["passive_breaches_uncured"] or summary["passive_breaches_overdue"]:
        LOGGER.warning(
            "passive cure check failed uncured=%d overdue=%d",
            summary["passive_breaches_uncured"],
            summary["passive_breaches_overdue"],
        )
        raise RuntimeError("passive breach cure deadline failed; inspect results/summary.json")
    summary["_runtime_seconds"] = elapsed
    LOGGER.info(
        "simulation finished runtime=%.2fs active=%d unsuitable=%d passive_opened=%d passive_cured=%d passive_uncured=%d",
        elapsed,
        summary["active_breaches"],
        summary["unsuitable_trades"],
        summary["passive_breaches_opened"],
        summary["passive_breaches_cured"],
        summary["passive_breaches_uncured"],
    )
    return summary
