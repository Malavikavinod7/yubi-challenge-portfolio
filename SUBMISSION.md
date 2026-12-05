# Problem 5 – Autonomous Portfolio Management System

Candidate Name: [YOUR NAME]  
Institution & Roll Identifier: [VIT | ROLL NUMBER]  
GitHub Repository Link: [URL]  
Target Commit Hash: [SHA]

## 1. Problem Definition

Manage client accounts for 504 trading days within suitability and mandate limits.

## 2. Solution Approach

The loop marks accounts, applies ratings, scans breaches and rebalances. Compliance repairs invalid proposals; execution records cent positions and fees.

## 3. User Interface Design

The HTML report shows tier performance, NAV paths and compliance events.

## 4. System Architecture & Technical Approach

Python 3.11 and NumPy 2.2.6. `MarketAnalyst` fits trailing Ledoit-Wolf covariance without look-ahead. `RiskAgent` calculates covariance volatility, 60-day CVaR(95), drawdown and defensive stress targets. `verify.py` independently estimates covariance and replays the ledger.

## 5. Invariants, Concurrency & Edge Conditions

All active, unsuitable and uncured passive breach counts are zero. Passive breaches are scanned daily and cured within five days. Thirty-two tests pass; six stress scenarios passed independent replay. The simulation is sequential and omits scheduled client cash flows.

## 6. Empirical Benchmarks & Performance Metrics

Seed 42, 504 days, 50 accounts; static benchmarks hold initial eligible allocations. Returns and volatility are annualized. Sharpe subtracts daily CASH returns; CASH is flat at 0%. Configured assumptions are 75% normal / 25% stressed regimes, annual log excess returns of 5% equity, 1% investment-grade bonds and 3% high-yield bonds; stress returns are -20%, -5% and -10%. Normal drift matches these probability-weighted targets. Assumptions are not strategy-fitted.

| Tier | Active return / vol / cap / Sharpe / max DD | Static benchmark return / vol / Sharpe / max DD |
|---|---|---|
| 1 | -0.93% / 3.48% / 6% / -0.25 / 7.05% | -0.80% / 5.66% / -0.11 / 10.95% |
| 2 | 3.47% / 6.05% / 8% / 0.60 / 10.78% | 1.53% / 6.81% / 0.26 / 12.38% |
| 3 | 7.02% / 8.46% / 11% / 0.84 / 13.52% | 3.67% / 10.25% / 0.40 / 17.53% |
| 4 | 8.83% / 11.05% / 15% / 0.82 / 17.80% | 5.47% / 13.09% / 0.47 / 21.43% |
| 5 | 9.47% / 13.90% / 22% / 0.72 / 22.30% | 5.98% / 13.88% / 0.49 / 22.46% |

With 90% volatility target and 2pp asset-class-band headroom, passive openings fell from 1,338 (max-volatility 900, equity-band 413, credit-floor 25) to 360 (288, 47, 25). All 360 cured within one day; uncured is 0. Turnover fell from $13.08m to $9.17m (-29.9%) and costs from $7,051 to $5,167 (-26.7%).

Five-seed mean Sharpe (active / static / no de-risk): tier 1 0.114/-0.071/0.115; tier 2 0.126/-0.198/0.139; tier 3 0.150/-0.181/0.172; tier 4 0.147/-0.162/0.174; tier 5 0.023/-0.158/0.047. Static results invert too, showing two-year path noise. Tier 1 seed 42 trails static: per-account equity +$728, bonds -$2,500, costs $83. The positive $3,788 cash-drag measure means cash avoided losses. Sharpe treatment is correct.

Stress de-risking lowers mean Sharpe in tiers 2–5 and raises costs. Regime switches require three consecutive signal days. Each seed cell lists active Sharpe / static Sharpe / per-account turnover ($000s) / costs ($):

| Tier | Seed 0 | Seed 1 | Seed 2 | Seed 3 | Seed 4 |
|---|---|---|---|---|---|
| 1 | -0.048/-0.236/117/86 | -0.617/-0.874/99/72 | -0.089/-0.231/98/71 | 1.080/0.751/94/68 | 0.243/0.235/85/61 |
| 2 | -0.165/-0.397/199/125 | -0.650/-1.014/203/122 | -0.120/-0.464/160/96 | 0.973/0.441/201/127 | 0.592/0.446/159/96 |
| 3 | -0.154/-0.379/247/144 | -0.594/-0.927/231/123 | -0.089/-0.471/187/98 | 1.006/0.481/254/146 | 0.579/0.393/215/119 |
| 4 | -0.100/-0.359/280/154 | -0.554/-0.867/227/105 | -0.150/-0.487/200/83 | 0.931/0.518/280/149 | 0.608/0.384/214/101 |
| 5 | -0.249/-0.354/240/107 | -0.721/-0.854/252/95 | -0.329/-0.490/204/73 | 0.918/0.527/254/105 | 0.494/0.383/200/71 |

Replay verified 25,200 marks and 2,015 fills; seed 42 simulation took 7.61 seconds.

## 7. Trade-Off Analysis & Scalability Limits

Windows timings for 504 days, seed 42; end-to-end includes independent replay:

| Accounts | Simulation | Simulation + verifier |
|---:|---:|---:|
| 50 | 8.44s | 13.44s |
| 200 | 51.22s | 98.01s |
| 500 | 123.04s | 181.06s |

Runtime grows with account-day records; replay adds material time at scale.

## 8. AI Assistance Audit Log

See `notes/ai_audit.md` for measured rejection causes and fixes. Hypothesis 6.170.28 and its transitive dependency are pinned in `uv.lock`.
