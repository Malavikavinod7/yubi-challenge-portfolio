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

Seed 42 on the checked-in 50-account sample opened and cured 582 passive breaches; maximum duration was one day, with zero overdue or uncured. There were 2,797 approvals, 582 passive-cure repairs and zero rejections. Before turnover-aware initial allocation, there were 8 rejects (all turnover cap) and 58 turnover-cap repairs; afterward both counts were zero. The final local Python 3.12.10 run took 7.09 seconds for simulation and passed independent replay. Docker build/runtime was not measurable in this environment because the shell was denied access to Docker Desktop's Linux-engine pipe. Results are synthetic, not live performance.

## 7. Trade-Off Analysis & Scalability Limits

The per-account daily loop is the primary scaling cost. At 500 accounts, tier model portfolios with client-specific tilts, warm-started numerical optimization and process-level account parallelism are reasonable next steps. Aggregating cross-account bond orders would need deterministic fair allocation of partial fills. Current independent account execution avoids that allocation problem.

## 8. AI Assistance Audit Log

See `notes/ai_audit.md` for measured rejection causes and fixes. Hypothesis 6.170.28 and its transitive dependency are pinned in `uv.lock`.
