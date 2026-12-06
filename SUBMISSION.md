# Submission Header: Problem 5 - Autonomous Portfolio Management System

Candidate Name: Malavika Vinod

Institution & Roll Number: Vellore Institute of Technology| 23BAI10805

GitHub Repository Link: https://github.com/Malavikavinod7/yubi-challenge-portfolio

Target Commit Hash: 10ebeca1c7e3fff672e61e511710078a00526fd8

## 1. Problem Definition

Manage 50 client accounts for 504 trading days with cooperating agents, with zero compliance breaches and zero unsuitable trades. A risk tier (1-5) fixes each client's asset-class bands, volatility cap, credit floor, issuer and sector caps, and liquidity buffer. Prices and ratings move, so limits can be breached without a trade; the system must cure those too.

## 2. Solution Approach with Use Case

1. The profile becomes a mandate.
2. Daily, positions are marked and rating events applied.
3. Accounts are scanned for passive breaches; a breach triggers a cure rebalance.
4. The Manager proposes targets; Compliance simulates the post-trade portfolio and approves, repairs (scales the trade toward current holdings) or rejects.
5. Execution trades with costs; holdings are kept in cents.
6. Decisions go to a hash-chained audit log and an HTML report.

Trade-offs:

- **Headroom:** the Manager targets 90% of the volatility cap and stays inside band, issuer and sector limits; Compliance enforces the hard limits. Issuer-cap passive breaches fell 546 to 0, at the cost of some unused risk budget.
- **Full covariance** over per-asset volatility: costlier, but the diagonal version understated risk.
- **De-risking off by default:** over 20 seeds it lowered Sharpe in tiers 2-5 without reducing drawdown.

## 3. User Interface Design

`results/report.html` shows tier performance, NAV paths and compliance events. Limits live in `config/rules.yaml`; CLI flags are in the README.

## 4. System Architecture & Technical Approach

Per account, weights w satisfy w >= 0, sum(w) = 1 (no shorting or leverage), asset-class bands, issuer and sector caps, credit floor, cash >= buffer, and sqrt(w^T Sigma w) <= volatility cap. Sigma is a Ledoit-Wolf shrunk covariance of trailing returns using data up to the current day only. The Manager is rule-based, not a return optimizer: an equity target inside the tier band, spread equally over eligible names under issuer and sector caps, the rest defensive. If volatility exceeds 90% of the cap, bisection scales the defensive sleeve.

Agents are plain Python classes: Profiler, Analyst, Manager, Risk (volatility, CVaR(95), drawdown), Compliance, Execution. The ledger uses integer cents; the audit log is SHA-256-chained JSONL.

## 5. Invariants, Concurrency & Edge Conditions

- **Active breach:** a trade that creates or worsens a violation. Must be 0.
- **Unsuitable trade:** a trade moving a portfolio away from its mandate. Must be 0.
- **Passive breach:** market-caused; detected the same day, cured within a configured number of days; while open, only reducing trades are allowed.
- NAV equals cash plus holdings to the cent; no negative positions.
- verify.py replays the ledger and recomputes covariance and all rules without agent code.

Default run (50 accounts, seed 42, 8.13s): 0 active, 0 unsuitable, 0 uncured. 343 passive breaches, all cured within a day (volatility 260, equity band 50, credit floor 25, liquidity buffer 8). 

All 34 tests pass, including a Hypothesis test on Compliance, a random-weights full run, a sabotage test the verifier must catch, tamper detection, no look-ahead and determinism. Six stress scenarios (crash_40, rate_shock, downgrade_wave, mass_withdrawal, liquidity_freeze, correlation_one) pass. Not modeled: scheduled client cash flows, default losses.

## 6. Empirical Benchmarks & Performance Metrics

Windows, Python 3.11, NumPy 2.2.6, 12th Gen Intel Core i5-12500H; generated prices, seeds 0-19, $100,000 accounts. Regimes 75% normal / 25% stressed; annual log excess-return targets 5% equity, 1% investment-grade, 3% high-yield; cash 0%. Static benchmark: tier-eligible targets, rebalanced every 21 days with the same costs. Mean +/- SD, Sharpe / max drawdown:

| Tier | Active | Static |
|---|---|---|
| 1 | 0.31+/-0.65 / 5.4+/-2.1% | 0.28+/-0.66 / 8.4+/-3.4% |
| 2 | 0.47+/-0.70 / 8.8+/-4.1% | 0.30+/-0.70 / 9.7+/-4.4% |
| 3 | 0.52+/-0.71 / 11.9+/-5.3% | 0.35+/-0.69 / 13.8+/-5.9% |
| 4 | 0.52+/-0.68 / 15.1+/-6.2% | 0.38+/-0.69 / 17.3+/-7.1% |
| 5 | 0.46+/-0.69 / 19.4+/-8.0% | 0.38+/-0.69 / 18.3+/-7.4% |

Sharpe gaps are small against the seed spread; the drawdown reduction in tiers 1-4 is the clearer benefit. Tier 5 active drawdown is higher, and active costs more (tier 3: $125.54 vs $22.53).

## 7. Trade-Off Analysis & Scalability Limits

Simulation / with verifier: 50 accounts 7.82s / 13.20s; 200 accounts 32.33s / 53.58s; 500 accounts 74.42s / 127.56s. 10x accounts takes 9.5x longer, close to the 3-minute limit end-to-end; the sequential per-account daily loop is the bottleneck. Remedy: a process pool across accounts, one model portfolio per tier with client adjustments, streaming verifier state.

## 8. AI Assistance Audit Log

Tools: Codex (implementation), Claude (design review, test planning), GitHub Copilot (publishing to GitHub).

- **Diagonal covariance:** generated RiskAgent summed (w_i * sigma_i)^2, ignoring correlations. I found it reading the code; correlation_one had passed because it asserted no volatility increase. Fixed with sqrt(w^T Sigma w) everywhere plus a hand-computed two-asset test.
- **Sharpe:** initial execution costs omitted; fixed.
- **Static benchmark:** fee-free buy-and-hold flattered the comparison; now rebalanced with the same costs.

Details: notes/ai_audit.md.
