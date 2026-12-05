# Problem 5 – Autonomous Portfolio Management System

Candidate Name: [YOUR NAME]  
Institution & Roll Identifier: [VIT | ROLL NUMBER]  
GitHub Repository Link: [URL]  
Target Commit Hash: [SHA]

## 1. Problem Definition

Manage independent client accounts over 504 trading days while enforcing mandate and suitability limits.

## 2. Solution Approach

The loop marks accounts, applies ratings, scans passive breaches, and rebalances on schedule, under stress or for a cure. Compliance repairs invalid proposals by bisection. Execution records integer-cent positions and fees.

## 3. User Interface Design

The static HTML report shows tier performance, NAV paths, compliance decisions and passive breach events.

## 4. System Architecture & Technical Approach

Python 3.11 uses NumPy 2.2.6. `MarketAnalyst` fits Ledoit-Wolf covariance from trailing 20 daily returns through the decision day, in sorted ticker order. `RiskAgent` calculates annualized sqrt(w^T Sigma w), trailing 60-day CVaR(95), and current drawdown from linked NAV. Under stress, it moves the equity target 40% toward the tier minimum; the manager scales defensive holdings to the covariance cap while preserving the equity floor. `verify.py` independently estimates covariance and replays the ledger without importing compliance code.

## 5. Invariants, Concurrency & Edge Conditions

Active breaches from trades, unsuitable trades and uncured passive breaches are zero. Passive breaches are scanned daily and cured within five trading days; trades while open must strictly reduce each breach. The 31-test suite covers covariance and compliance properties, full-horizon random proposals, accounting, audit tampering and replay, determinism, look-ahead, crashes, perfect correlation, downgrades, withdrawals, delistings, NaNs, infeasible mandates and zero volatility. Simulation is sequential and does not model scheduled client cash flows.

## 6. Empirical Benchmarks & Performance Metrics

Seed 42, 504 days, 50 accounts. Static benchmarks hold the tier's initial eligible allocation. Returns and volatility are annualized; drawdown is peak-to-trough. Sharpe uses daily excess returns over CASH, which is flat at the 0% risk-free rate in this synthetic sample.

| Tier | Strategy return / vol / cap / Sharpe / max DD | Static benchmark return / vol / Sharpe / max DD |
|---|---|---|
| 1 | -0.58% / 3.52% / 6% / -0.15 / 6.26% | -0.41% / 5.57% / -0.05 / 9.75% |
| 2 | 3.91% / 6.12% / 8% / 0.66 / 9.71% | 1.48% / 6.63% / 0.25 / 11.22% |
| 3 | 5.84% / 8.56% / 11% / 0.71 / 13.22% | 2.30% / 9.96% / 0.28 / 16.48% |
| 4 | 6.84% / 11.13% / 15% / 0.65 / 17.32% | 3.03% / 12.79% / 0.30 / 20.59% |
| 5 | 6.46% / 14.19% / 22% / 0.51 / 22.13% | 3.24% / 13.58% / 0.30 / 21.70% |

| Tier | Previous realized vol / cap | Covariance run realized vol / cap |
|---|---:|---:|
| 1 | 5.49% / 6% | 3.52% / 6% |
| 2 | 7.87% / 8% | 6.12% / 8% |
| 3 | 10.72% / 11% | 8.56% / 11% |
| 4 | 13.32% / 15% | 11.13% / 15% |
| 5 | 15.61% / 22% | 14.19% / 22% |

The covariance model reduced realized volatility in every tier. Passive openings changed from 36 (credit-floor 25, liquidity-buffer 11) to 1,338 (max-volatility 900, equity-band 413, credit-floor 25). All were cured; maximum duration was one day. Turnover rose from $10.14m to $13.08m (+29%); costs rose from $5,023 to $7,051 (+40%). Five-seed mean Sharpe (seeds 0–4) was 0.36, 0.22, 0.06, -0.06 and -0.20 for tiers 1–5.

Tier 1 trails its static benchmark in this seed: return -0.58% vs -0.41%, Sharpe -0.15 vs -0.05. Average per-account asset P&L was +$301 equity and -$1,364 bonds, with $92 in costs; the $1,905 positive cash-drag counterfactual shows cash avoided some losses. The shortfall reflects this synthetic bond path and active risk-driven rebalancing, not a Sharpe or NAV defect. Replay verified 25,200 marks and 4,026 fills. Python 3.11 simulation took 9.22 seconds. Docker's Linux engine was unavailable, so container runtime was not measured.

## 7. Trade-Off Analysis & Scalability Limits

Windows timings for 504 days, seed 42; end-to-end includes independent replay:

| Accounts | Simulation | Simulation + verifier |
|---:|---:|---:|
| 50 | 9.69s | 15.29s |
| 200 | 35.10s | 56.59s |
| 500 | 85.71s | 140.32s |

Runtime grows with account-day records. Replay costs more as account count rises; parallel account processing is a possible next step.

## 8. AI Assistance Audit Log

See `notes/ai_audit.md` for measured rejection causes and fixes. Hypothesis 6.170.28 and its transitive dependency are pinned in `uv.lock`.
