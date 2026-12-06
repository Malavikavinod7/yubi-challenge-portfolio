# Problem 5 – Autonomous Portfolio Management System

- Candidate Name: Malavika Vinod
- Institution & Roll Identifier: VIT/23BAI10805
- GitHub Repository Link: https://github.com/Malavikavinod7/yubi-challenge-portfolio
- Target Commit Hash: see submission form

## 1. Problem Definition

Manage client accounts over 504 trading days within mandate and suitability limits.

## 2. Solution Approach

The daily loop marks positions, applies rating events, scans passive breaches and rebalances. Compliance repairs proposals; execution records cent holdings, turnover and costs.

## 3. User Interface Design

The HTML report presents tier performance, NAV paths and compliance events.

## 4. System Architecture & Technical Approach

Python 3.11 and NumPy 2.2.6. `MarketAnalyst` fits trailing Ledoit-Wolf covariance without look-ahead. `RiskAgent` calculates covariance-based portfolio volatility, historical CVaR(95) and current drawdown. It can propose a defensive target after three consecutive stress signals, but de-risking is disabled by default: across 20 seeds it reduced mean Sharpe in tiers 2–5 and did not improve mean drawdown. `verify.py` independently replays the ledger and recomputes covariance.

## 5. Invariants, Concurrency & Edge Conditions

Default run: 504 days, 50 accounts, seed 42, 8.13s. It had zero active breaches, unsuitable trades and uncured passive breaches; all 343 passive breaches were cured within one day. Counts by rule: max volatility 260, equity band 50, credit floor 25, liquidity buffer 8; issuer and sector 0. Rule counts may overlap. Independent replay verified 25,200 marks and 1,457 fills. Each of six stress scenarios passed replay with zero active, unsuitable and uncured breaches. All 34 tests passed. Simulation is sequential; scheduled client cash flows are omitted.

## 6. Empirical Benchmarks & Performance Metrics

Market calibration used generated prices for seeds 0–19, 504 days per seed, Windows, Python 3.11.18 and NumPy 2.2.6. Regimes are 75% normal / 25% stressed. Annual log excess-return targets are 5% equity, 1% investment-grade (including government) and 3% high-yield; stressed log returns are -20%, -5% and -10%. Normal drift makes the regime-weighted log drift equal each target. CASH is flat at 0% and is the Sharpe risk-free series. Prices apply `exp(mu + epsilon)` with mean-zero shocks and no half-variance correction. Implied annual arithmetic returns are 11.14% equity, 1.37% IG/government and 3.37% HY. Government and HY each have one ticker. Rating downgrades change eligibility only; default losses are not modeled.

Across seeds 0–19, results average $100,000 accounts. Sharpe and max drawdown are mean ± sample SD; turnover and costs are per-account means. Static uses tier-eligible targets, rebalanced every 21 days with the same execution costs.

| Tier | Active Sharpe / max drawdown | Static Sharpe / max drawdown | No de-risk Sharpe / max drawdown | Active turnover / costs | Static turnover / costs |
|---:|---:|---:|---:|---:|---:|
| 1 | 0.31 ± 0.65 / 5.4% ± 2.1% | 0.28 ± 0.66 / 8.4% ± 3.4% | 0.31 ± 0.65 / 5.4% ± 2.1% | $101.1k / $73.72 | $46.3k / $28.42 |
| 2 | 0.47 ± 0.70 / 8.8% ± 4.1% | 0.30 ± 0.70 / 9.7% ± 4.4% | 0.49 ± 0.71 / 8.8% ± 4.1% | $181.4k / $110.81 | $52.3k / $27.25 |
| 3 | 0.52 ± 0.71 / 11.9% ± 5.3% | 0.35 ± 0.69 / 13.8% ± 5.9% | 0.54 ± 0.71 / 11.8% ± 5.4% | $225.6k / $125.54 | $66.0k / $22.53 |
| 4 | 0.52 ± 0.68 / 15.1% ± 6.2% | 0.38 ± 0.69 / 17.3% ± 7.1% | 0.53 ± 0.67 / 14.9% ± 6.2% | $255.6k / $130.76 | $76.6k / $17.10 |
| 5 | 0.46 ± 0.69 / 19.4% ± 8.0% | 0.38 ± 0.69 / 18.3% ± 7.4% | 0.47 ± 0.71 / 19.3% ± 8.1% | $230.8k / $93.72 | $79.2k / $15.89 |

## 7. Trade-Off Analysis & Scalability Limits

Windows, seed 42, 504 days; end-to-end includes independent replay:

| Accounts | Simulation | Simulation + verifier |
|---:|---:|---:|
| 50 | 7.82s | 13.20s |
| 200 | 32.33s | 53.58s |
| 500 | 74.42s | 127.56s |

At 10× accounts, simulation takes 9.5× longer; replay adds 53.14s at 500. Daily per-account valuation and compliance loops dominate; replay independently processes each account-day. Future work could batch those loops and stream verifier state without sharing rule code.

## 8. AI Assistance Audit Log

Codex and Claude assisted implementation and review. Diagonal-only covariance understated volatility; the original `correlation_one` changed price paths without asserting higher measured volatility. Return and Sharpe now include initial execution costs and use daily excess returns. The static benchmark changed from fee-free buy-and-hold to scheduled rebalancing with the same costs. Tests and independent replay validated the fixes; see `notes/ai_audit.md`.
