# AI Assistance Audit

- The initial compliance test run found that higher risk tiers allowed a `B` credit floor while the rating order stopped at `BB`, raising a lookup error during random proposals. The rating order now includes `B`; the test was rerun.
- During simulation wiring review, execution returned cent holdings into a field later interpreted as fractional weights. The fill path now deducts costs from NAV and converts cent balances back to fractional account weights before the next market update.
