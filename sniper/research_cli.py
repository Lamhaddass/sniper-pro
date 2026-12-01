"""V0.3 local CSV entry point, auditable exports, and offline HTML comparison."""

from collections import Counter
import csv
from dataclasses import fields
from decimal import Decimal
from html import escape
import json
from pathlib import Path

from .engine import Config, load_csv
from .intelligence import AgentConfig
from .walkforward import WalkConfig, walk_forward


def configure(parser, decimal_argument):
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--kind", choices=["synthetic", "user-csv-unverified"], required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--agent-config", type=Path, help="Optional local JSON overrides for AgentConfig")
    for name, default in (("fast", 9), ("slow", 21), ("rsi-period", 14), ("expiry-bars", 1), ("step-seconds", 60)):
        parser.add_argument(f"--{name}", type=int, default=default)
    for name, default in (("payout", "0.80"), ("stake", "1"), ("initial-balance", "100"), ("fee", "0"), ("adverse-bps", "0")):
        parser.add_argument(f"--{name}", type=decimal_argument, default=Decimal(default))
    parser.add_argument("--tie", choices=["refund", "loss"], default="refund")
    parser.add_argument("--min-train", type=int, default=300)
    parser.add_argument("--test-bars", type=int, default=200)
    parser.add_argument("--gap-bars", type=int, default=5)
    parser.add_argument("--holdout-fraction", type=float, default=0.2)
    parser.add_argument("--ml", action="store_true", help="Enable local centroid ML with purged chronological training")


def load_agent_config(path):
    if path is None:
        return AgentConfig()
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    allowed = {f.name for f in fields(AgentConfig)}
    if not isinstance(raw, dict) or set(raw)-allowed:
        raise ValueError("agent config must be an object with known AgentConfig keys only")
    for key in ("min_payout", "max_drawdown_fraction"):
        if key in raw:
            raw[key] = Decimal(str(raw[key]))
    ac = AgentConfig(**raw)
    ac.validate()
    return ac


def html_report(report):
    e = lambda v: escape(str(v))
    rate = lambda v: "N/A" if v is None else f"{v:.2%}"
    units = lambda v: "N/A" if v is None else f"{Decimal(v):.4f}"
    final = report["final_holdout"]
    rows = []
    for fold in report["walk_forward"]+[final]:
        for version in ("v02", "v03"):
            r = fold[version]
            rows.append("<tr>"+"".join(f"<td>{e(v)}</td>" for v in (
                fold["id"], version.upper(), f"[{fold['test_start']}, {fold['test_end_exclusive']})", r["trades"],
                r["wins"], r["losses"], r["ties"], rate(r["win_rate_excluding_refunds"]), r["net_units"],
                units(r["observed_expectancy_units_per_trade"]), r["max_closed_trade_drawdown_units"], rate(r["signal_coverage"])))+"</tr>")
    cards = []
    for version in ("v02", "v03"):
        r = final[version]
        cards.append(f"<article><h3>{version.upper()} · final holdout</h3><strong>{e(r['net_units'])} virtual units</strong>"
                     f"<p>{r['trades']} simulations · {r['wins']} wins / {r['losses']} losses / {r['ties']} refunded ties</p>"
                     f"<p>Observed wins/(wins+losses): {rate(r['win_rate_excluding_refunds'])}<br>"
                     f"Observed expectancy: {units(r['observed_expectancy_units_per_trade'])} units/trade</p></article>")
    reason_counts = Counter(f"{a['agent']}: {reason}" for log in report["signal_logs"] for a in log["agents"] if a["vote"] in ("ABSTAIN", "BLOCK") for reason in a["reasons"])
    reason_list = "".join(f"<li>{e(k)} — {v}</li>" for k, v in reason_counts.most_common())
    examples = [log for log in report["signal_logs"] if log["simulation_status"] == "SIMULATED"][:3]
    examples += [log for log in report["signal_logs"] if log["fold"] == "final-holdout"][:2]
    evidence = "".join(f"<details><summary>{e(log['fold'])} · signal {log['signal_index']} · {e(log['simulation_status'])}</summary><pre>{e(json.dumps(log, indent=2))}</pre></details>" for log in examples)
    limitations = "".join(f"<li>{e(x)}</li>" for x in report["limitations"])
    cfg = report["config"]["simulation"]
    models = [{"fold": f["id"], "status": f["ml_status"], "fit_end_exclusive": f["fit_end_exclusive"], "first_test_signal": f["first_test_signal"], "model": f["model"]} for f in report["walk_forward"]+[final]]
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>QUOTEX AI SNIPER PRO · V0.3 offline comparison</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f4f5f2;color:#243335;font:16px/1.6 system-ui,sans-serif}}main{{max-width:1180px;margin:auto;padding:32px 24px}}h1{{font-size:30px;line-height:1.2}}h2{{font-size:22px}}h3{{font-size:18px}}.label{{font-size:13px;letter-spacing:.06em;color:#206555}}.notice{{padding:18px;background:#fff0d7;border-left:4px solid #986324}}.compare{{display:flex;flex-wrap:wrap;gap:30px}}article{{flex:1;min-width:240px}}strong{{font-size:23px}}section{{border-top:1px solid #c7cfca;margin-top:28px;padding-top:14px}}.scroll{{overflow:auto;max-height:500px}}table{{border-collapse:collapse;width:100%;font-size:13px}}td,th{{text-align:left;padding:10px;white-space:nowrap;border-bottom:1px solid #ccd5ce}}summary,a{{color:#206555}}summary{{cursor:pointer;margin:10px 0}}pre{{overflow:auto;max-height:450px;background:#e6ece7;padding:16px;font-size:12px}}code{{overflow-wrap:anywhere;font-size:12px}}li{{margin:6px 0}}footer{{margin-top:28px;font-size:13px}}.darija{{font-size:17px;line-height:1.9}}p{{overflow-wrap:anywhere}}
</style></head><body><main><div class="label">OFFLINE / V0.3 MULTI-AGENT INTELLIGENCE / LOCAL CPU ONLY</div><h1>QUOTEX AI SNIPER PRO</h1>
<p class="notice"><b>{e(report['data']['kind'].upper())} DATA · SIMULATION ONLY</b><br>No Quotex connection, orders, Telegram or cloud hosting. Scores are not winning probabilities. These results establish no profit or real-market edge.</p>
<p class="darija" lang="ar" dir="rtl">هاد النسخة كتقارن تحليل الثمن والمؤشرات وحالة السوق، وكتمنع السينيال إلا كان تعارض أو خطر. النتائج هنا تجريبية؛ ماشي دليل على الربح. الـML اختياري ومحلي، والمراجعين الخارجيين معطّلين.</p>
<p>Source declaration: {e(report['data']['source'])}<br>{report['candles']} completed bars · {cfg['step_seconds']} seconds/bar · input rights/authenticity unverified.</p>
<section><h2>Final chronological holdout · [{final['test_start']}, {final['test_end_exclusive']})</h2>
<p>{e(final['v03']['start_time'])} to {e(final['v03']['end_time_exclusive'])}, UTC end exclusive. Parameters were fixed before evaluation.</p><div class="compare">{''.join(cards)}</div>
<p>Payout {e(cfg['payout'])} net profit/stake on a win; fee {e(cfg['fee'])} units per settlement; adverse entry {e(cfg['adverse_bps'])} bps; expiry {cfg['expiry_bars']} bars; tie policy {e(cfg['tie'])}.</p>
<p>No-refund break-even wins/(wins+losses): {rate(float(final['v03']['breakeven_win_rate_no_refunds']))}. This threshold is arithmetic, not a forecast. Refund-adjusted thresholds and pooled walk-forward results are in report.json.</p></section>
<section><h2>Same-window comparison · V0.2 baseline vs V0.3</h2><p>Every window resets to {e(cfg['initial_balance'])} virtual units. V0.2 keeps the preserved EMA/RSI policy; V0.3 adds agreement and risk gates. Fewer trades do not demonstrate better signals.</p>
<div class="scroll"><table><thead><tr><th>Evaluation window</th><th>Version</th><th>Bar indexes</th><th>Trades</th><th>Wins</th><th>Losses</th><th>Refunds</th><th>Observed win rate</th><th>Net units</th><th>Units/trade</th><th>Max closed DD, units</th><th>Coverage</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div></section>
<section><h2>Abstentions and risk vetoes</h2><p>Counts cover all evaluated bars in walk-forward and holdout. Multiple agents can abstain on the same bar.</p><ul>{reason_list}</ul></section>
<section><h2>Signal evidence and provenance</h2><p>Each evaluated bar has an audit record, including abstentions. Trade rows link to signal IDs. Raw exports: <a href="signals.jsonl">signals.jsonl</a> · <a href="trades.csv">trades.csv</a> · <a href="report.json">report.json</a>.</p>{evidence}
<p>Input SHA-256: <code>{e(report['provenance']['data_sha256'])}</code><br>Run ID: <code>{e(report['provenance']['run_id'])}</code><br>Source code SHA-256: <code>{e(report['provenance']['code_sha256'])}</code></p></section>
<section><h2>Chronology and reproducibility</h2><details><summary>Frozen configuration</summary><pre>{e(json.dumps(report['config'], indent=2))}</pre></details>
<details><summary>Optional ML training boundaries and model snapshots</summary><pre>{e(json.dumps(models, indent=2))}</pre></details><ul>{limitations}</ul></section>
<footer>Independent research prototype. No affiliation with Quotex. Local, zero third-party runtime dependencies. See README.md and docs/V03_DESIGN.md.</footer></main></body></html>'''


def write_report(report, out):
    """Render and serialize before creating the destination; never overwrite a run."""
    out = Path(out)
    rendered = html_report(report)
    summary = {k: v for k, v in report.items() if k != "signal_logs"}
    summary["audit"] = {"file": "signals.jsonl", "records": len(report["signal_logs"])}
    serialized = json.dumps(summary, indent=2, allow_nan=False)
    audit = "".join(json.dumps(log, sort_keys=True, allow_nan=False)+"\n" for log in report["signal_logs"])
    out.mkdir(parents=True, exist_ok=False)
    (out/"report.html").write_text(rendered, encoding="utf-8")
    (out/"report.json").write_text(serialized, encoding="utf-8")
    (out/"signals.jsonl").write_text(audit, encoding="utf-8")
    columns = ["fold", "version", "signal_id", "signal_index", "entry_index", "exit_index", "signal_available_at", "entry_time", "expiry_time", "direction", "entry", "exit", "outcome", "pnl_units", "balance_units"]
    with (out/"trades.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for fold in report["walk_forward"]+[report["final_holdout"]]:
            for version in ("v02", "v03"):
                for trade in fold[version]["ledger"]:
                    writer.writerow(dict(fold=fold["id"], version=version, **trade))


def execute(args):
    cfg = Config(**{f.name: getattr(args, f.name) for f in fields(Config) if f.name != "split"})
    cfg.validate()
    ac = load_agent_config(args.agent_config)
    candles, sha = load_csv(args.csv, cfg.step_seconds)
    wc = WalkConfig(args.min_train, args.test_bars, args.gap_bars, args.holdout_fraction, args.ml)
    report = walk_forward(candles, cfg, ac, wc, {"kind": args.kind, "source": args.source, "filename": args.csv.name, "sha256": sha})
    write_report(report, args.out)
    print(f"V0.3 OFFLINE DEMO ONLY: wrote {args.out / 'report.html'}")
    return 0
