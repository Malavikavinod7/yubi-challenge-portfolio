from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "results"
DEFAULT_RULES = json.loads((ROOT / "config" / "rules.yaml").read_text())
ASSETS = [f"A{i:02}" for i in range(DEFAULT_RULES["market_model"]["risky_asset_count"])] + ["CASH"]


def load_rules(path: str | Path | None = None) -> dict[str, Any]:
    rules_path = Path(path) if path else ROOT / "config" / "rules.yaml"
    return json.loads(rules_path.read_text())
