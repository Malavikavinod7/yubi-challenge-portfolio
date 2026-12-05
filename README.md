# Autonomous Portfolio Management System

## Architecture

`models.py` defines instruments, clients and mandates. `config.py` loads rules and run paths; `market.py` builds the universe and generates or loads prices; `clients.py` loads or generates accounts. In `agents/`, `profiler.py` builds mandates, `analyst.py` estimates trailing returns and Ledoit-Wolf covariance, `manager.py` proposes allocations, `risk.py` computes covariance-based volatility, CVaR(95), drawdown and an optional stress-defensive target, `compliance.py` repairs proposals and tracks passive breaches, and `execution.py` fills cent-denominated positions and applies costs. Stress de-risking requires three consecutive signals and is off by default because it reduced mean Sharpe in tiers 2–5 without improving mean drawdown over 20 seeds.

`ledger.py` calculates performance and the rebalanced static reference; `audit.py` maintains the SHA-256 event chain. `simulation.py` runs the daily loop, `report.py` writes the HTML report, and `cli.py` handles command-line options. `verify.py` independently replays the ledger and recomputes covariance without importing the compliance agent. `scenarios.py`, `stress.py` and `scale.py` define and run stress cases and performance measurements.

## Run

Requires Docker with the Linux engine running. The one-command run builds the pinned Python image, runs the sample-price and sample-client simulation, then runs the independent verifier:

```sh
make run
```

Equivalent direct Docker commands:

```sh
docker build -t yubi-portfolio .
docker run --rm -v "$(pwd)/results:/app/results" yubi-portfolio
```

The simulation writes `results/summary.json`, `results/report.html` and `results/audit.jsonl`. The console summary reports tier Sharpe ratios and counts of active breaches, unsuitable trades, passive breaches opened and cured, and uncured breaches. The container runs the verifier after simulation; it checks the audit chain, daily NAV marks, cent accounting, turnover and compliance rules, and exits nonzero if it finds an active, unsuitable or uncured passive breach.

## CLI

Run directly from the repository with Python 3.11 and the locked dependencies:

```sh
python -m portfolio
python -m portfolio.verify
```

Options are `--accounts N`, `--days N`, `--seed N`, `--rules PATH`,
`--prices PATH`, `--clients PATH`, `--scenario NAME` and `--bench`.
Defaults are in `config/rules.yaml`. `--rules` reads JSON syntax (the checked-in
file uses a `.yaml` extension). Price CSVs need a `date` column and ticker
columns; client CSVs use `client_id,risk_tier,horizon_years,liquidity_buffer,turnover_cap,esg_exclusions`,
with semicolon-separated sector exclusions. Unknown price tickers are treated
as generic BBB equities.

For Docker, pass options through `ARGS`, for example:

```sh
make run ARGS="--accounts 200 --days 504 --seed 7"
```

`--scenario` accepts `crash_40`, `rate_shock`, `downgrade_wave`,
`mass_withdrawal`, `liquidity_freeze` or `correlation_one`. `--bench` compares
active, static and no-de-risk strategies over the configured 20 seeds.

## Checks and measurements

```sh
make test
make stress
make bench
make scale
```

`make test` runs the locked pytest and Hypothesis test groups. `make stress`
simulates all six scenarios and independently verifies each one. `make bench`
prints tier metrics across the configured seed range. `make scale` measures
simulation and verifier time at the configured account counts. Synthetic
market assumptions, limits and run defaults are in `config/rules.yaml`;
sample CSVs are in `data/sample/`.
