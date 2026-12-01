"""Local file-only command line. No account, network, or order functionality."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from html import escape
import json
import math
from pathlib import Path
import random
import sys

from .engine import Config, backtest, load_csv
from .research_cli import configure, execute


def decimal_argument(value):
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError("expected a decimal number") from exc


def generate(path: Path, bars: int = 1500, seed: int = 42):
    if bars < 100:
        raise ValueError("generate at least 100 bars")
    if path.exists():
        raise ValueError("sample file already exists; choose another path")
    rng = random.Random(seed)
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    price = 1.10000
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["timestamp", "open", "high", "low", "close"])
        for i in range(bars):
            op = price
            price = max(0.01, op + rng.gauss(0, 0.00022) + 0.00004 * math.sin(i / 70))
            hi = max(op, price) + rng.uniform(0.00001, 0.0002)
            lo = max(0.00001, min(op, price) - rng.uniform(0.00001, 0.0002))
            writer.writerow([(start + timedelta(minutes=i)).isoformat(), *[f"{v:.5f}" for v in (op, hi, lo, price)]])
    return {"kind": "synthetic", "generator": "random-gaussian-sine-v1", "seed": seed, "bars": bars}


def html_report(report: dict) -> str:
    sections = []
    for key, title in (("development", "Development period"), ("holdout", "Chronological holdout")):
        result = report[key]
        rate = result["win_rate_excluding_refunds"]
        rate = "N/A" if rate is None else f"{rate:.1%}"
        rows = "".join("<tr>" + "".join(f"<td>{escape(str(t[k]))}</td>" for k in ("entry_time", "direction", "outcome", "pnl_units", "balance_units")) + "</tr>" for t in result["ledger"])
        sections.append(f'''<section><h2>{title}</h2>
        <p>{escape(result['start_time'])} to {escape(result['end_time_exclusive'])} (UTC, end exclusive)</p>
        <div class="metrics"><span><b>{result['trades']}</b>resolved simulations</span>
        <span><b>{rate}</b>wins / (wins + losses)</span><span><b>{escape(result['net_units'])}</b>net virtual units</span>
        <span><b>{escape(result['max_closed_trade_drawdown_units'])}</b>max closed-trade drawdown, units</span></div>
        <p>Wins {result['wins']} · losses {result['losses']} · refunded ties {result['ties']}. Each period starts with {escape(report['config']['initial_balance'])} virtual units.</p>
        <details><summary>Full simulated ledger ({result['trades']} entries)</summary><div class="scroll"><table>
        <thead><tr><th>Entry time, UTC</th><th>Direction</th><th>Outcome</th><th>Net units</th><th>Balance units</th></tr></thead><tbody>{rows}</tbody></table></div></details></section>''')
    limitations = "".join(f"<li>{escape(x)}</li>" for x in report["limitations"])
    config = escape(json.dumps(report["config"], indent=2))
    source = escape(report["data"]["source"])
    kind = escape(report["data"]["kind"])
    return f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
    <title>QUOTEX AI SNIPER PRO · Offline demo</title><style>
    *{{box-sizing:border-box}}body{{margin:0;background:#f5f5f2;color:#202e32;font:16px/1.6 system-ui,sans-serif}}main{{max-width:1100px;margin:auto;padding:36px 28px}}h1{{font-size:30px;line-height:1.2;margin:12px 0}}h2{{font-size:22px}}.tag{{color:#166457;font-weight:700;letter-spacing:.06em}}.notice{{border-left:4px solid #ac6524;padding:12px 18px;background:#fff2df}}section{{border-top:1px solid #cad2d0;margin-top:30px;padding-top:12px}}.metrics{{display:flex;flex-wrap:wrap;gap:28px;margin:20px 0}}.metrics span{{min-width:170px;font-size:13px}}b{{display:block;font-size:25px}}table{{border-collapse:collapse;width:100%;font-size:13px}}th,td{{padding:9px;text-align:left;border-bottom:1px solid #d7ddda;white-space:nowrap}}.scroll{{overflow:auto;max-height:400px}}summary{{cursor:pointer;color:#166457}}pre{{overflow:auto;background:#e9eeeb;padding:20px}}code{{overflow-wrap:anywhere}}a{{color:#166457}}footer{{font-size:13px;margin-top:30px}}</style>
    <main><div class="tag">OFFLINE RESEARCH / V0.2 DEMO FOUNDATION</div><h1>QUOTEX AI SNIPER PRO</h1>
    <p class="notice"><strong>{kind.upper()} DATA · SIMULATED RESULTS ONLY.</strong> No account connection or live trades. EMA/RSI baseline; no AI model. These results do not establish profitability.</p>
    <p>Source: {source}<br>{report['candles']} completed candles · {report['config']['step_seconds']} seconds per bar · time-ordered split at index {report['split_index']}.</p>
    {''.join(sections)}<section><h2>Assumptions & reproducibility</h2>
    <p>Break-even win rate without refunds under these payout/cost assumptions: {float(report['breakeven_win_rate_no_refunds']):.2%}. This is a model threshold, not a forecast.</p>
    <details><summary>Frozen parameters</summary><pre>{config}</pre></details><p>Input SHA-256: <code>{escape(report['data']['sha256'])}</code></p>
    <ul>{limitations}</ul></section><footer>Independent research prototype. No affiliation with Quotex. See docs/RESEARCH.md for permission and dependency findings.</footer></main></html>'''


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline EMA/RSI research only. No broker connections.")
    commands = parser.add_subparsers(dest="command", required=True)
    sample = commands.add_parser("sample", help="Generate explicitly synthetic CSV")
    sample.add_argument("--out", type=Path, required=True)
    sample.add_argument("--bars", type=int, default=1500)
    sample.add_argument("--seed", type=int, default=42)
    run = commands.add_parser("backtest", help="Analyze a local completed-candle CSV")
    run.add_argument("--csv", type=Path, required=True)
    run.add_argument("--out", type=Path, required=True, help="New report directory; will not overwrite")
    run.add_argument("--source", required=True, help="Honest dataset provenance label")
    run.add_argument("--kind", choices=["synthetic", "user-csv-unverified"], required=True)
    for name, default in (("fast", 9), ("slow", 21), ("rsi-period", 14), ("expiry-bars", 1), ("step-seconds", 60)):
        run.add_argument(f"--{name}", type=int, default=default)
    for name, default in (("payout", "0.80"), ("stake", "1"), ("initial-balance", "100"), ("fee", "0"), ("adverse-bps", "0")):
        run.add_argument(f"--{name}", type=decimal_argument, default=Decimal(default))
    run.add_argument("--tie", choices=["refund", "loss"], default="refund")
    run.add_argument("--split", type=float, default=0.7)
    research = commands.add_parser("research", help="V0.3 offline agents, purged walk-forward and final holdout")
    configure(research, decimal_argument)
    args = parser.parse_args(argv)
    try:
        if args.command == "sample":
            metadata = generate(args.out, args.bars, args.seed)
            print(json.dumps(metadata))
            return 0
        if args.command == "research":
            return execute(args)
        cfg = Config(**{key: getattr(args, key) for key in Config.__dataclass_fields__})
        cfg.validate()
        candles, digest = load_csv(args.csv, cfg.step_seconds)
        report = backtest(candles, cfg)
        report["data"] = {"source": args.source, "kind": args.kind, "sha256": digest, "filename": args.csv.name, "provenance_verified": False}
        report["generated_at_utc"] = datetime.now(timezone.utc).isoformat()
        rendered = html_report(report)
        args.out.mkdir(parents=True, exist_ok=False)
        (args.out / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
        (args.out / "report.html").write_text(rendered, encoding="utf-8")
        ledger = [dict(period=period, **t) for period in ("development", "holdout") for t in report[period]["ledger"]]
        columns = ["period", "signal_index", "entry_index", "exit_index", "signal_available_at", "entry_time", "expiry_time", "direction", "entry", "exit", "outcome", "pnl_units", "balance_units"]
        with (args.out / "trades.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            writer.writerows(ledger)
        print(f"OFFLINE DEMO ONLY: wrote {args.out / 'report.html'}")
        return 0
    except (OSError, ValueError, ArithmeticError, TypeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
