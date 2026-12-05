from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np


class VerificationError(RuntimeError):
    pass


def _close(left: float, right: float, tolerance: float) -> bool:
    return math.isclose(left, right, rel_tol=0, abs_tol=tolerance)


def _rule_magnitudes(
    weights: dict[str, float],
    mandate: dict[str, Any],
    rules: dict[str, Any],
    instruments: dict[str, dict[str, str]],
    covariance_tickers: tuple[str, ...],
    covariance: np.ndarray,
) -> dict[str, float]:
    tolerance = rules["numeric_tolerances"]["compliance"]
    magnitude: dict[str, float] = {}
    total_error = abs(sum(weights.values()) - 1)
    shortfall = max((max(0.0, -value) for value in weights.values()), default=0.0)
    if max(total_error, shortfall) > tolerance:
        magnitude["long_only_or_fully_invested"] = max(total_error, shortfall)
    cash_gap = mandate["liquidity_buffer"] - weights.get("CASH", 0)
    if cash_gap > tolerance:
        magnitude["liquidity_buffer"] = cash_gap

    equity = sum(
        weight
        for ticker, weight in weights.items()
        if instruments.get(ticker, {}).get("asset_class") == "Equity"
    )
    equity_gap = max(mandate["equity_min"] - equity, equity - mandate["equity_max"], 0)
    if equity_gap > tolerance:
        magnitude["equity_band"] = equity_gap
    vector = np.asarray([weights.get(ticker, 0.0) for ticker in covariance_tickers])
    portfolio_volatility = math.sqrt(max(float(vector @ covariance @ vector), 0.0))
    volatility_gap = portfolio_volatility - mandate["max_volatility"]
    if volatility_gap > tolerance:
        magnitude["max_volatility"] = volatility_gap

    issuers: dict[str, float] = defaultdict(float)
    sectors: dict[str, float] = defaultdict(float)
    restricted_weight = 0.0
    low_rating_weight = 0.0
    rating_order = {
        rating: index for index, rating in enumerate(rules["market_model"]["rating_order"])
    }
    floor = rating_order[mandate["credit_floor"]]
    for ticker, weight in weights.items():
        item = instruments.get(ticker)
        if item is None or ticker == "CASH" or weight <= 0:
            continue
        issuers[item["issuer"]] += weight
        sectors[item["sector"]] += weight
        if item["sector"] in mandate["restricted_sectors"]:
            restricted_weight += weight
        if rating_order[item["rating"]] > floor:
            low_rating_weight += weight

    issuer_gap = max(issuers.values(), default=0) - rules["single_issuer_cap"]
    sector_gap = max(sectors.values(), default=0) - rules["sector_cap"]
    if issuer_gap > tolerance:
        magnitude["single_issuer_cap"] = issuer_gap
    if sector_gap > tolerance:
        magnitude["sector_cap"] = sector_gap
    if restricted_weight > tolerance:
        magnitude["restricted_sector"] = restricted_weight
    if low_rating_weight > tolerance:
        magnitude["credit_floor"] = low_rating_weight
    return magnitude


def _volatility_estimate(
    history: list[dict[str, float]], rules: dict[str, Any]
) -> tuple[tuple[str, ...], np.ndarray]:
    analytics = rules["analytics"]
    window = analytics["return_window_days"]
    tickers = tuple(sorted(ticker for ticker in history[-1] if ticker != "CASH"))
    if len(history) < window + 1 or not tickers:
        return tickers, np.zeros((len(tickers), len(tickers)))
    sample = history[-analytics["history_days"] :]
    prices = np.asarray(
        [[row[ticker] for ticker in tickers] for row in sample[-(window + 1) :]], dtype=float
    )
    returns = (
        np.divide(
            prices[1:],
            prices[:-1],
            out=np.ones_like(prices[1:]),
            where=prices[:-1] > 0,
        )
        - 1
    )
    centered = returns - returns.mean(axis=0)
    empirical = centered.T @ centered / returns.shape[0]
    dimension = len(tickers)
    mean_variance = float(np.trace(empirical) / dimension)
    distance = empirical - mean_variance * np.eye(dimension)
    dispersion = float(np.sum(distance * distance) / dimension)
    if dispersion > 0:
        fourth_moment = (centered * centered).T @ (centered * centered)
        estimation_noise = float(
            np.sum(fourth_moment / returns.shape[0] - empirical * empirical)
            / (dimension * returns.shape[0])
        )
        shrinkage = min(max(estimation_noise, 0.0), dispersion) / dispersion
        empirical = (1 - shrinkage) * empirical
        diagonal = np.diag_indices(dimension)
        empirical[diagonal] += shrinkage * mean_variance
    return tickers, empirical * rules["calculation"]["annualization_days"]


def _check_hash_chain(rows: list[dict[str, Any]]) -> None:
    previous = "0" * 64
    for index, row in enumerate(rows):
        body = {key: value for key, value in row.items() if key != "hash"}
        digest = hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        if row.get("previous") != previous or row.get("hash") != digest:
            raise VerificationError(f"audit hash chain failed at record {index}")
        previous = digest


def verify(audit_path: Path, summary_path: Path) -> dict[str, Any]:
    rows = [
        json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines() if line
    ]
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    _check_hash_chain(rows)
    start = next((row for row in rows if row.get("type") == "run_start"), None)
    if start is None:
        raise VerificationError("audit is missing run metadata")
    rules = start["rules"]
    tolerances = rules["numeric_tolerances"]
    rating_order = {
        rating: index for index, rating in enumerate(rules["market_model"]["rating_order"])
    }
    base_instruments = {key: dict(value) for key, value in start["instruments"].items()}
    cure_days = int(rules["passive_breach_cure_days"])
    mandates: dict[str, dict[str, Any]] = {}
    states: dict[str, dict[str, Any]] = {}
    base_ratings = {key: value["rating"] for key, value in base_instruments.items()}
    ratings: dict[str, dict[str, str]] = {}
    open_breaches: dict[tuple[str, str], dict[str, Any]] = {}
    expected_timeline: list[dict[str, Any]] = []
    fill_keys: set[tuple[str, int]] = set()
    pending_proposals: set[tuple[str, int]] = set()
    pending_decisions: dict[tuple[str, int], str] = {}
    active_breaches = unsuitable_trades = 0
    mark_count = fill_count = 0
    scan_keys: set[tuple[str, int]] = set()
    market_history: list[dict[str, float]] = []
    market_rows: dict[int, dict[str, float]] = {}
    volatility_by_day: dict[int, tuple[tuple[str, ...], np.ndarray]] = {}

    def scan(
        account: str, day: int, weights: dict[str, float], instruments: dict[str, dict[str, str]]
    ) -> dict[str, float]:
        magnitudes = _rule_magnitudes(
            weights,
            mandates[account],
            rules,
            instruments,
            states[account]["covariance_tickers"],
            states[account]["covariance"],
        )
        for key in list(open_breaches):
            if key[0] != account:
                continue
            if key[1] not in magnitudes:
                opened = open_breaches.pop(key)
                duration = day - opened["day"] + 1
                if duration > cure_days:
                    raise VerificationError(
                        f"passive breach exceeded cure deadline: {key} ({duration} days)"
                    )
                expected_timeline.append(
                    {
                        "event": "cured",
                        "account": account,
                        "rule": key[1],
                        "opened_day": opened["day"],
                        "day": day,
                        "days_open": duration,
                        "magnitude": opened["magnitude"],
                    }
                )
        for rule, magnitude in magnitudes.items():
            key = (account, rule)
            if key not in open_breaches:
                open_breaches[key] = {"day": day, "magnitude": magnitude}
                expected_timeline.append(
                    {
                        "event": "opened",
                        "account": account,
                        "rule": rule,
                        "opened_day": day,
                        "day": day,
                        "days_open": 1,
                        "magnitude": magnitude,
                    }
                )
            else:
                open_breaches[key]["magnitude"] = magnitude
        return magnitudes

    for row in rows:
        kind = row.get("type")
        account = row.get("client")
        if kind == "run_start":
            continue
        if kind == "mandate":
            mandates[account] = {
                "liquidity_buffer": row["liquidity_buffer"],
                "turnover_cap": row["turnover_cap"],
                "equity_min": row["equity_min"],
                "equity_max": row["equity_max"],
                "credit_floor": row["credit_floor"],
                "max_volatility": row["max_volatility"],
                "restricted_sectors": row["restricted_sectors"],
            }
            states[account] = {
                "nav_cents": int(start["initial_nav_cents"]),
                "weights": {**{ticker: 0.0 for ticker in base_instruments}, "CASH": 1.0},
                "prices": None,
                "history": [],
                "covariance_tickers": (),
                "covariance": np.zeros((0, 0)),
                "day": -1,
            }
            ratings[account] = base_ratings.copy()
        elif kind == "rating_event":
            ratings[account][row["ticker"]] = row["rating"]
        elif kind == "mark":
            state = states[account]
            day = int(row["day"])
            if day != state["day"] + 1:
                raise VerificationError(f"missing or out-of-order market day for {account}: {day}")
            prices = row["prices"]
            if state["prices"] is not None:
                factors = {
                    ticker: prices.get(ticker, 0) / old if old > 0 else 0
                    for ticker, old in state["prices"].items()
                }
                growth = sum(
                    weight * factors.get(ticker, 0) for ticker, weight in state["weights"].items()
                )
                nav = max(0, int(round(state["nav_cents"] * growth)))
                weights = (
                    {
                        ticker: weight * factors.get(ticker, 0) / growth
                        for ticker, weight in state["weights"].items()
                    }
                    if growth > 0
                    else {"CASH": 1.0}
                )
            else:
                nav, weights = state["nav_cents"], state["weights"]
            if int(row["nav_cents"]) != nav:
                raise VerificationError(f"NAV mark mismatch for {account} on day {row['day']}")
            if set(row["weights"]) != set(weights) or any(
                not _close(row["weights"][k], weights[k], tolerances["audit"]) for k in weights
            ):
                raise VerificationError(f"weight mark mismatch for {account} on day {row['day']}")
            if day in market_rows:
                if prices != market_rows[day]:
                    raise VerificationError(f"accounts received different prices on day {day}")
            else:
                if day != len(market_history):
                    raise VerificationError(f"market replay is missing day {len(market_history)}")
                market_rows[day] = prices
                market_history.append(prices)
                volatility_by_day[day] = _volatility_estimate(market_history, rules)
            state["covariance_tickers"], state["covariance"] = volatility_by_day[day]
            state.update(nav_cents=nav, weights=weights, prices=prices, day=day)
            account_instruments = {key: dict(value) for key, value in base_instruments.items()}
            for ticker, rating in ratings[account].items():
                account_instruments[ticker]["rating"] = rating
            mark_count += 1
        elif kind in ("passive_scan", "passive_post_scan"):
            if kind == "passive_scan":
                key = (account, int(row["day"]))
                if key in scan_keys or key[1] == 0:
                    raise VerificationError(
                        f"duplicate or invalid passive scan for {account} day {key[1]}"
                    )
                scan_keys.add(key)
            account_state = states[account]
            account_instruments = {key: dict(value) for key, value in base_instruments.items()}
            for ticker, rating in ratings[account].items():
                account_instruments[ticker]["rating"] = rating
            magnitudes = scan(
                account, int(row["day"]), account_state["weights"], account_instruments
            )
            observed = row["magnitudes"]
            if set(observed) != set(magnitudes) or any(
                not _close(observed[k], magnitudes[k], tolerances["audit"]) for k in magnitudes
            ):
                raise VerificationError(f"passive scan mismatch for {account} on day {row['day']}")
        elif kind == "proposal":
            pending_proposals.add((account, int(row["day"])))
        elif kind == "withdrawal":
            state = states[account]
            amount = int(row["amount_cents"])
            before_nav = state["nav_cents"]
            if amount <= 0 or amount > before_nav:
                raise VerificationError(f"invalid withdrawal for {account} on day {row['day']}")
            expected = {
                ticker: int(round(before_nav * weight))
                for ticker, weight in state["weights"].items()
            }
            expected["CASH"] += before_nav - sum(expected.values())
            cash = expected.get("CASH", 0)
            shortfall = max(0, amount - cash)
            for ticker in sorted(
                (key for key in expected if key != "CASH"), key=lambda key: (-expected[key], key)
            ):
                sale = min(expected[ticker], shortfall)
                expected[ticker] -= sale
                shortfall -= sale
                cash += sale
                if shortfall == 0:
                    break
            if shortfall:
                raise VerificationError(f"withdrawal cannot be funded for {account}")
            expected["CASH"] = cash - amount
            holdings = {ticker: int(value) for ticker, value in row["holdings_cents"].items()}
            if holdings != expected or sum(holdings.values()) != before_nav - amount:
                raise VerificationError(
                    f"withdrawal accounting failed for {account} on day {row['day']}"
                )
            after_nav = before_nav - amount
            if int(row["nav_cents"]) != after_nav:
                raise VerificationError(
                    f"withdrawal NAV mismatch for {account} on day {row['day']}"
                )
            state.update(
                nav_cents=after_nav,
                weights={ticker: value / after_nav for ticker, value in holdings.items()},
            )
        elif kind == "fill":
            day = int(row["day"])
            state = states[account]
            holdings = {key: int(value) for key, value in row["holdings_cents"].items()}
            nav_after = int(row["nav_cents"])
            if any(value < 0 for value in holdings.values()) or sum(holdings.values()) != nav_after:
                raise VerificationError(f"cent accounting failed for {account} on day {day}")
            if state["nav_cents"] - int(row["cost_cents"]) != nav_after:
                raise VerificationError(f"post-cost NAV mismatch for {account} on day {day}")
            before = state["weights"]
            before_magnitudes = _rule_magnitudes(
                before,
                mandates[account],
                rules,
                account_instruments,
                state["covariance_tickers"],
                state["covariance"],
            )
            after = (
                {ticker: value / nav_after for ticker, value in holdings.items()}
                if nav_after
                else {"CASH": 1.0}
            )
            after_magnitudes = _rule_magnitudes(
                after,
                mandates[account],
                rules,
                account_instruments,
                state["covariance_tickers"],
                state["covariance"],
            )
            if any(
                after_magnitudes.get(rule, 0) > magnitude + tolerances["compliance"]
                for rule, magnitude in before_magnitudes.items()
            ) or any(
                rule not in before_magnitudes and magnitude > tolerances["compliance"]
                for rule, magnitude in after_magnitudes.items()
            ):
                active_breaches += 1
                raise VerificationError(
                    f"active breach created by trade for {account} on day {day}"
                )
            for (open_account, rule), _ in open_breaches.items():
                if (
                    open_account == account
                    and after_magnitudes.get(rule, 0)
                    >= before_magnitudes.get(rule, 0) - tolerances["progress"]
                ):
                    raise VerificationError(
                        f"trade did not reduce open passive breach {rule} for {account}"
                    )
            before_nav = state["nav_cents"]
            trade_turnover = sum(
                abs(holdings.get(ticker, 0) - int(round(before_nav * before.get(ticker, 0))))
                for ticker in set(holdings) | set(before)
            ) / (2 * max(rules["calculation"]["minimum_nav_cents"], before_nav))
            has_open_breach = any(key[0] == account for key in open_breaches)
            if (
                not has_open_breach
                and trade_turnover > mandates[account]["turnover_cap"] + tolerances["turnover"]
            ):
                raise VerificationError(f"turnover cap exceeded for {account} on day {day}")
            for ticker, item in account_instruments.items():
                if (
                    ticker != "CASH"
                    and item["sector"] in mandates[account]["restricted_sectors"]
                    and after.get(ticker, 0) > before.get(ticker, 0) + tolerances["progress"]
                ):
                    unsuitable_trades += 1
                    raise VerificationError(
                        f"unsuitable restricted purchase for {account}: {ticker}"
                    )
                if (
                    ticker != "CASH"
                    and rating_order[item["rating"]]
                    > rating_order[mandates[account]["credit_floor"]]
                    and after.get(ticker, 0) > before.get(ticker, 0) + tolerances["progress"]
                ):
                    unsuitable_trades += 1
                    raise VerificationError(f"unsuitable credit purchase for {account}: {ticker}")
            state.update(nav_cents=nav_after, weights=after)
            fill_keys.add((account, day))
            fill_count += 1
        elif kind == "compliance":
            key = (account, int(row["day"]))
            if key not in pending_proposals:
                raise VerificationError(
                    f"compliance decision without proposal for {account} day {row['day']}"
                )
            pending_decisions[key] = row["decision"]
            if row["decision"] == "REJECT" and key in fill_keys:
                raise VerificationError(
                    f"rejected proposal has a fill for {account} day {row['day']}"
                )
            if row["decision"] != "REJECT" and key not in fill_keys:
                raise VerificationError(
                    f"approved proposal is missing a fill for {account} day {row['day']}"
                )

    if open_breaches:
        raise VerificationError(f"uncured passive breaches remain: {len(open_breaches)}")
    if mark_count != len(states) * int(summary["days"]):
        raise VerificationError("audit is missing one or more daily market marks")
    if len(scan_keys) != len(states) * max(0, int(summary["days"]) - 1):
        raise VerificationError("audit is missing one or more passive compliance scans")
    actual_timeline = [
        {
            key: row[key]
            for key in ("event", "account", "rule", "opened_day", "day", "days_open", "magnitude")
        }
        for row in rows
        if row.get("type") == "passive_breach"
    ]
    if len(actual_timeline) != len(expected_timeline):
        raise VerificationError("passive breach timeline does not match the independent replay")
    summary_timeline = summary.get("passive_breach_timelines", [])
    if len(summary_timeline) != len(expected_timeline):
        raise VerificationError("summary passive timeline does not match the independent replay")
    for expected, actual, summarized in zip(expected_timeline, actual_timeline, summary_timeline):
        if expected != actual or expected != {k: summarized[k] for k in expected}:
            raise VerificationError("passive breach event differs from replay")

    for account, state in states.items():
        result = next((item for item in summary["clients"] if item["client_id"] == account), None)
        if result is None or result["final_nav_cents"] != state["nav_cents"]:
            raise VerificationError(f"final NAV does not replay for {account}")
        if set(result["final_weights"]) != set(state["weights"]) or any(
            not _close(
                result["final_weights"][ticker],
                state["weights"][ticker],
                tolerances["audit"],
            )
            for ticker in state["weights"]
        ):
            raise VerificationError(f"final weights do not replay for {account}")
    if active_breaches or unsuitable_trades or summary["passive_breaches_uncured"] != 0:
        raise VerificationError("audit contains an active, unsuitable, or uncured passive breach")
    return {
        "verified": True,
        "accounts": len(states),
        "marks": mark_count,
        "fills": fill_count,
        "active_breaches": active_breaches,
        "unsuitable_trades": unsuitable_trades,
        "passive_breaches_opened": len(expected_timeline) // 2,
        "passive_breaches_cured": len(expected_timeline) // 2,
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--audit", type=Path, default=Path("results/audit.jsonl"))
    parser.add_argument("--summary", type=Path, default=Path("results/summary.json"))
    args = parser.parse_args()
    try:
        result = verify(args.audit, args.summary)
    except VerificationError as error:
        logging.warning("independent verification failed: %s", error)
        raise
    logging.info("independent verifier passed: %s", json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
