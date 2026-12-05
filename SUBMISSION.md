# Problem 5 – Autonomous Portfolio Management System

Candidate Name: [YOUR NAME]  
Institution & Roll Identifier: [VIT | ROLL NUMBER]  
GitHub Repository Link: [URL]  
Target Commit Hash: [SHA]

## 1. Problem Definition

Manage independent client accounts over 504 trading days while preventing trades that breach client mandates or suitability constraints.

## 2. Solution Approach

Each client profile becomes a mandate. Daily market observations update risk and regime estimates using data through that date. The manager proposes weights monthly, after a regime transition, or to cure a passive breach. Compliance simulates the post-trade state and independently checks it. Failing proposals are scaled toward current weights by bisection; passive-cure trades must strictly reduce each open breach. Execution reserves for costs and records integer-cent fills.

## 3. User Interface Design

The static HTML report contains per-tier performance, client NAV paths, compliance decision totals and passive breach events. It requires no server.

## 4. System Architecture & Technical Approach

The Python 3.11 pipeline uses focused profiler, analyst, manager, risk, compliance, execution and audit components. The analyst estimates trailing means and per-asset annualized volatility from the prior 20 returns; the regime flag uses a rolling volatility threshold. Allocation is a deterministic constrained heuristic, not a general numerical optimizer. `verify.py` independently replays price marks, fees, cent accounting, allocation rules, turnover and passive timelines without importing the compliance code.

## 5. Invariants, Concurrency & Edge Conditions

An active breach is a trade that creates or worsens a mandate violation; target is zero. A passive breach results from market movement or a rating event without a trade; it is detected the same day, cured within five trading days, and all trades while open strictly reduce it. An unsuitable trade adds restricted or below-floor credit exposure; target is zero. The 22-test suite covers Hypothesis proposals, a 504-day random-optimizer simulation, accounting, audit tampering/replay, determinism, look-ahead, crashes, perfect correlation, downgrades, withdrawals, delistings, NaNs, infeasible mandates and zero volatility. The simulator remains sequential and does not model scheduled client deposits or withdrawals.

## 6. Empirical Benchmarks & Performance Metrics

Seed 42, 504 days and 50 accounts. Optimizer buffers are 1 percentage point below the hard issuer cap and 2 points below the hard sector cap; compliance still enforces 20% and 35%. Static benchmarks buy the tier's initial eligible allocation and hold it. Returns are annualized; volatility and max drawdown are annualized and peak-to-trough, respectively. Sharpe uses daily excess returns over CASH (flat at 0% risk-free in this synthetic sample).

| Tier | Strategy return / vol / Sharpe / max DD | Static benchmark return / vol / Sharpe / max DD |
|---|---|---|
| 1 | 0.04% / 5.49% / 0.03 / 9.14% | -0.41% / 5.57% / -0.05 / 9.75% |
| 2 | 1.94% / 7.87% / 0.28 / 13.10% | 1.48% / 6.63% / 0.25 / 11.22% |
| 3 | 3.41% / 10.72% / 0.37 / 17.15% | 2.30% / 9.96% / 0.28 / 16.48% |
| 4 | 4.83% / 13.32% / 0.42 / 20.81% | 3.03% / 12.79% / 0.30 / 20.59% |
| 5 | 5.45% / 15.61% / 0.42 / 24.05% | 3.24% / 13.58% / 0.30 / 21.70% |

Tier 1's near-zero Sharpe is a synthetic-market outcome, not benchmark underperformance: the tier returned 0.04% versus -0.41% for its static benchmark. Across its 14 accounts, equity price moves contributed +$2,147, bond moves -$2,034, and costs were $41.59; cash held back losses during the negative bond/equity periods (cash-versus-risky counterfactual +$319). The generated market has modest positive drift interrupted by common stress periods; eligible AAA bonds and a narrow equity band constrain diversification. There is no Sharpe risk-free-rate bug after correction.

The optimizer buffer reduced passive openings from 582 to 36: issuer-cap 546→0, credit-floor 25→25 and liquidity-buffer 11→11 (no sector breaches either run). All 36 remaining events were cured within one day; uncured and overdue are zero. Total turnover fell from $10,296,322 to $10,141,309 (-$155,014, -1.5%); total costs fell from $5,089 to $5,023 (-$66, -1.3%). The final simulation took 7.56 seconds locally; all 24 tests passed, and independent replay verified 25,200 marks and 2,861 fills. Docker runtime could not be measured because access to Docker Desktop's Linux-engine pipe was denied. Results are synthetic, not live performance.

## 7. Trade-Off Analysis & Scalability Limits

Measured locally on Windows, 504 days, seed 42; timings include independent replay:

| Accounts | Simulation | Simulation + verifier |
|---:|---:|---:|
| 50 | 9.03s | 18.65s |
| 200 | 49.72s | 83.59s |
| 500 | 115.05s | 201.21s |

Runtime grows with account-day records; audit replay costs nearly as much as simulation at 500 accounts. Parallel accounts and deterministic shared-order allocation are possible next steps.

## 8. AI Assistance Audit Log

See `notes/ai_audit.md` for measured rejection causes and fixes. Hypothesis 6.170.28 and its transitive dependency are pinned in `uv.lock`.
