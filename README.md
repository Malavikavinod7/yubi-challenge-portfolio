# Autonomous Portfolio Management System

## Architecture

`models.py` defines instruments, clients and mandates. `config.py` loads rules and defines run paths and the default asset list. `market.py` builds the universe, generates synthetic prices and loads price CSVs; `clients.py` loads or generates client accounts. The `agents/` package contains `profiler.py` (`ClientProfiler`, which builds mandates), `analyst.py` (`MarketAnalyst`, which estimates trailing returns, Ledoit-Wolf covariance and stress from data through the current day), `manager.py` (`PortfolioManager`, which proposes allocations with cash and compliance headroom), `risk.py` (`RiskAgent`, which computes covariance volatility, trailing CVaR(95), current drawdown and a stressed defensive target), `compliance.py` (`ComplianceAgent` and passive breach tracking), and `execution.py` (`ExecutionAgent`, which fills integer-cent positions and applies costs). `ledger.py` calculates performance metrics and static benchmarks; `audit.py` maintains the SHA-256 event chain. `simulation.py` runs the daily event loop, `report.py` writes the HTML report, and `cli.py` parses command-line options. `verify.py` independently replays the ledger and calculates covariance without importing the compliance agent.

The daily simulation updates market values, scans passive breaches, and rebalances on schedule, after a confirmed stress regime, or to cure a breach. Stress switches require three consecutive signal days by default. Sample prices and clients are seeded synthetic CSVs. External CSV inputs are accepted with `--prices` and `--clients`.

## Run

Requires Docker with the Linux engine running.

```sh
make run
make bench
make stress
make scale
```

The CLI accepts `--accounts N`, `--days N`, `--seed N`, `--rules PATH`,
`--prices PATH`, and `--scenario NAME`. Defaults for account count, trading days,
seed, and benchmark seeds are in `config/rules.yaml`. `--rules` selects a JSON
rules file (the checked-in `.yaml` file uses JSON syntax); the default is
`config/rules.yaml`. `--prices` reads a CSV with a `date` column and ticker
columns. `--scenario` selects a named stress scenario; see `make stress`.
`make stress` runs `crash_40`, `rate_shock`, `downgrade_wave`,
`mass_withdrawal`, `liquidity_freeze`, and `correlation_one` through simulation
and independent replay.

For Docker runs, pass CLI options through `ARGS`, for example:

```sh
make run ARGS="--accounts 200 --days 504 --seed 7"
```

Outputs are written to `results/summary.json`, `results/report.html` and `results/audit.jsonl`. `make test` uses the pinned Hypothesis test group in `uv.lock`. The trading container uses Python 3.11 and pinned NumPy; dependencies are locked in `uv.lock`.

The container runs `portfolio.verify` after the simulation. The independent replay checks the audit hash chain, daily NAV marks, cent accounting, turnover and compliance rules, then compares final positions against the summary. It exits nonzero if it finds an active, unsuitable or uncured passive breach.

Price CSV format: `date,<ticker...>` with one row per trading day. Unknown tickers are accepted as generic BBB equities. Client CSV format: `client_id,risk_tier,horizon_years,liquidity_buffer,turnover_cap,esg_exclusions`; exclusions are semicolon-separated sector names. Limits and thresholds live in `config/rules.yaml`.

Synthetic market assumptions are configured in `config/rules.yaml`: 75% normal and 25% stressed regimes; unconditional annual log excess-return targets of 5% for equities, 1% for investment-grade bonds, and 3% for high-yield bonds; and a 0% risk-free cash return. Conditional stressed log returns are -20%, -5%, and -10%, respectively. Optimizer targets include configurable issuer, sector, asset-class-band, and volatility headroom; compliance checks the hard limits. The locked development groups include Hypothesis, pytest, and Ruff. Allocation is a deterministic heuristic rather than a general numerical optimizer. See `SUBMISSION.md` for measured results and limitations.
