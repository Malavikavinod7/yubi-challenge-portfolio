# Problem 5 – Autonomous Portfolio Management System

Candidate Name: [YOUR NAME]  
Institution & Roll Identifier: [VIT | ROLL NUMBER]  
GitHub Repository Link: [URL]  
Target Commit Hash: [SHA]

## 1. Problem Definition

Manage independent client accounts over 504 trading days while preventing trades that breach client mandates or suitability constraints.

## 2. Solution Approach

Each client profile becomes a mandate. Daily market observations update risk and regime estimates using data through that date. On a monthly date, material drift, cash flow or regime change, the manager proposes target weights. Compliance simulates the post-trade state and independently checks it. Failing proposals are scaled toward current weights by bisection; if no feasible trade exists, the account holds. Execution applies costs and records integer-cent fills. This favors explainable and auditable decisions over a more complex optimizer.

## 3. User Interface Design

The static HTML report contains per-tier performance, client NAV paths, compliance decision totals and passive breach events. It requires no server.

## 4. System Architecture & Technical Approach

The Python 3.11 pipeline uses focused profiler, analyst, manager, risk, compliance, execution and audit components. The current analyst computes trailing means and a pooled rolling volatility from data through the decision date; the stress flag uses a fixed volatility threshold. Allocation distributes exposure across eligible assets with issuer and sector limits, using a deterministic heuristic rather than a general numerical optimizer. The standalone risk component estimates volatility, historical CVaR and drawdown. This reference version is deliberately small and does not claim globally optimal allocations.

## 5. Invariants, Concurrency & Edge Conditions

An active breach is a trade that creates or worsens a mandate violation; target is zero. A passive breach results from market movement or a rating event without a trade; it should be detected the same day, cured within the configured grace period, and all trades while open reduce its measured severity. An unsuitable trade moves exposure away from the mandate, including a prohibited purchase; target is zero. Compliance independently checks post-trade allocation constraints, providing defense in depth. Tests cover randomized proposals, allocation accounting, audit hash integrity and causal analytics. This prototype does not yet model client cash flows, rating-event breach cure, CVaR/volatility gating, delistings, a replay engine or broad adversarial scenarios; those are required before claiming production-grade compliance. Accounts run sequentially.

## 6. Empirical Benchmarks & Performance Metrics

Run `make bench` for five seeds and a mean/range report. Metrics include annualized return, volatility, Sharpe ratio, maximum drawdown, turnover and transaction costs by tier. Environment and timings are recorded by the runner. Results are synthetic and are not evidence of live investment performance.

## 7. Trade-Off Analysis & Scalability Limits

The per-account daily loop is the primary scaling cost. At 500 accounts, tier model portfolios with client-specific tilts, warm-started numerical optimization and process-level account parallelism are reasonable next steps. Aggregating cross-account bond orders would need deterministic fair allocation of partial fills. Current independent account execution avoids that allocation problem.

## 8. AI Assistance Audit Log

See `notes/ai_audit.md`. The implementation review caught an accounting edge case: a withdrawal larger than cash could make cash negative. The fix sells liquid holdings before posting the withdrawal and logs an infeasible withdrawal if the portfolio cannot fund it.
