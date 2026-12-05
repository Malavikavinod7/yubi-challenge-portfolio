from __future__ import annotations

import json
from typing import Any

from portfolio.config import RESULTS


def render_report(summary: dict[str, Any], runtime_seconds: float) -> None:
    table = "".join(
        f"<tr><td>{r['tier']}</td><td>{r['accounts']}</td><td>{r['annualized_return']:.2%}</td><td>{r['volatility']:.2%}</td><td>{r['sharpe']:.2f}</td><td>{r['max_drawdown']:.2%}</td><td>{r['benchmark']['annualized_return']:.2%}</td><td>{r['benchmark']['volatility']:.2%}</td><td>{r['benchmark']['sharpe']:.2f}</td><td>{r['benchmark']['max_drawdown']:.2%}</td><td>${r['transaction_costs']:.2f}</td><td>${r['return_contributions'].get('Bond', 0):.2f}</td><td>${r['return_contributions'].get('Equity', 0):.2f}</td><td>${r['cash_drag']:.2f}</td></tr>"
        for r in summary["tiers"]
    )
    clients_js = json.dumps([{"id": c["client_id"], "nav": c["nav"]} for c in summary["clients"]])
    passive_rows = "".join(
        f"<tr><td>{e['account']}</td><td>{e['rule']}</td><td>{e['opened_day']}</td><td>{e['day']}</td><td>{e['days_open']}</td><td>{e['magnitude']:.6f}</td></tr>"
        for e in summary["passive_breach_timelines"]
        if e["event"] == "opened"
    )
    html = f"""<!doctype html><meta charset=utf-8><title>Portfolio simulation</title><style>body{{font:15px system-ui;max-width:1100px;margin:2em auto;color:#18212b}}table{{border-collapse:collapse}}td,th{{padding:.6em;border-bottom:1px solid #ddd}}canvas{{width:100%;height:360px;border:1px solid #ddd}}</style><h1>Portfolio simulation</h1><p>Seed {summary["seed"]} · {summary["accounts"]} accounts · {summary["days"]} trading days · {runtime_seconds:.2f}s</p><p>Active breaches: {summary["active_breaches"]} · Unsuitable trades: {summary["unsuitable_trades"]} · Passive opened/cured/uncured: {summary["passive_breaches_opened"]}/{summary["passive_breaches_cured"]}/{summary["passive_breaches_uncured"]} · Maximum open days: {summary["passive_breaches_max_days_open"]}</p><h2>Compliance decisions</h2><p>Approved: {summary["decisions"]["APPROVE"]} · Repaired: {summary["decisions"]["REPAIR"]} · Rejected: {summary["decisions"]["REJECT"]}</p><ul>{"".join(f"<li>{kind}: {rule} ({count})</li>" for kind, reasons in summary["decision_reasons"].items() for rule, count in sorted(reasons.items()))}</ul><h2>Tier and static benchmark metrics</h2><table><tr><th>Tier</th><th>Accounts</th><th>Return</th><th>Volatility</th><th>Sharpe</th><th>Max DD</th><th>Bench return</th><th>Bench vol</th><th>Bench Sharpe</th><th>Bench max DD</th><th>Costs</th><th>Bond P&amp;L</th><th>Equity P&amp;L</th><th>Cash drag*</th></tr>{table}</table><p>*Cash drag is the cumulative counterfactual effect versus fully investing the cash allocation in the risky sleeve.</p><h2>Passive breaches by rule</h2><pre>{json.dumps(summary["passive_breaches_by_rule"], indent=2)}</pre><h2>NAV paths</h2><canvas id=c width=1000 height=360></canvas><h2>Passive breach timeline</h2><table><tr><th>Account</th><th>Rule</th><th>Opened</th><th>Observed</th><th>Days open</th><th>Opening magnitude</th></tr>{passive_rows}</table><script>const data={clients_js},ctx=document.querySelector('canvas').getContext('2d');data.forEach((x,i)=>{{ctx.beginPath();ctx.strokeStyle='hsl('+i*37%360+',55%,45%)';x.nav.forEach((v,j)=>{{const px=j/(x.nav.length-1)*1000,py=340-(v/x.nav[0]-0.7)*180;if(j)ctx.lineTo(px,py);else ctx.moveTo(px,py)}});ctx.stroke()}})</script>"""
    (RESULTS / "report.html").write_text(html)
