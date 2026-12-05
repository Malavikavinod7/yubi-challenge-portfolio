# Autonomous Portfolio Management System

## Architecture

`ClientProfiler` validates profiles and builds mandates. `MarketAnalyst` computes trailing returns, per-asset volatility and a causal stress flag using data available by the decision date. `PortfolioManager` proposes long-only allocations and reserves cash for fees and compliance headroom. `ComplianceAgent` independently checks post-trade asset-class, issuer, sector, credit, liquidity, volatility and turnover limits, repairing a violation by bisection or holding. `ExecutionAgent` converts approved targets to integer-cent positions and applies transaction costs. `AuditLog` records proposals, decisions, marks and fills in a SHA-256 hash chain.

The daily simulation updates market values and checks a monthly or stressed-regime rebalance trigger. Sample prices and clients are seeded synthetic CSVs. External CSV inputs are accepted with `--prices` and `--clients`.

## Run

Requires Docker with the Linux engine running.

```sh
make run
make bench
```

Outputs are written to `results/summary.json`, `results/report.html` and `results/audit.jsonl`. `make test` uses the pinned Hypothesis test group in `uv.lock`. The trading container uses Python 3.11 and the standard library, so runtime has no package downloads.

The container runs `portfolio.verify` after the simulation. The independent replay checks the audit hash chain, daily NAV marks, cent accounting, turnover and compliance rules, then compares final positions against the summary. It exits nonzero if it finds an active, unsuitable or uncured passive breach.

Price CSV format: `date,<ticker...>` with one row per trading day. Unknown tickers are accepted as generic BBB equities. Client CSV format: `client_id,risk_tier,horizon_years,liquidity_buffer,turnover_cap,esg_exclusions`; exclusions are semicolon-separated sector names. Configurable limits live in `config/`.

The implementation uses Python's standard library only, so its dependency lock is empty and runtime package installation is unnecessary. It does not use the requested scientific Python stack or a general numerical optimizer. See `SUBMISSION.md` for other limitations.
