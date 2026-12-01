"""Separate closed-bar momentum experiment; frozen V0.3 source stays untouched."""

import argparse
import csv
from dataclasses import asdict, fields
from decimal import Decimal
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import sys

from sniper.__main__ import decimal_argument
from sniper.engine import Config, load_csv
from sniper.intelligence import AgentConfig, build_features
from sniper.walkforward import WalkConfig, aggregate, code_digest, digest, json_safe, simulate_agents
from .momentum_agent import MomentumConfig, add_momentum_features
from .simulator import replay

ARMS = ('control_v03', 'momentum_filter')


def experiment_code_digest():
    files=sorted(Path(__file__).parent.glob('*.py'))
    return digest({p.name:sha256(p.read_bytes()).hexdigest() for p in files})


def compare(candles, cfg=Config(), ac=AgentConfig(), wc=WalkConfig(), mc=MomentumConfig(), data=None):
    cfg.validate()
    ac.validate()
    wc.validate(len(candles),cfg,ac)
    mc.validate()
    if wc.ml_enabled:
        raise ValueError('this fixed ablation compares momentum only; ML must remain disabled')
    if not data or data.get('kind') not in ('synthetic','user-csv-unverified') or not data.get('sha256') or not data.get('source','').strip():
        raise ValueError('explicit data kind, source and SHA-256 required')
    if mc.lookback_bars>=wc.min_train:
        raise ValueError('momentum lookback must fit within initial history')
    features=add_momentum_features(candles,build_features(candles,cfg,ac),mc)
    config=json_safe({'simulation':asdict(cfg),'agents':asdict(ac),'walkforward':asdict(wc),'momentum':asdict(mc)})
    provenance={'data_sha256':data['sha256'],'config_sha256':digest(config),'core_code_sha256':code_digest(),
                'experiment_code_sha256':experiment_code_digest()}
    provenance['code_sha256']=digest({'core':provenance['core_code_sha256'],'experiment':provenance['experiment_code_sha256']})
    provenance['experiment_id']=digest(dict(provenance,data=data))
    development_end=int(len(candles)*(1-wc.holdout_fraction))
    windows=[]
    for start in range(wc.min_train+wc.gap_bars+1,development_end,wc.test_bars):
        end=min(start+wc.test_bars,development_end)
        if end-start>=cfg.expiry_bars:
            windows.append((f'walk-{len(windows)+1}',start,end))
    windows.append(('final-holdout',development_end,len(candles)))
    folds,logs=[],{arm:[] for arm in ARMS}
    for fold_id,start,end in windows:
        fold={'id':fold_id,'test_start':start,'test_end_exclusive':end}
        for arm in ARMS:
            arm_provenance=dict(provenance,run_id=digest({'experiment_id':provenance['experiment_id'],'arm':arm}))
            if arm=='control_v03':
                result,audit=simulate_agents(candles,features,cfg,ac,start,end,arm_provenance,fold_id)
            else:
                result,audit=replay(candles,features,cfg,ac,start,end,arm_provenance,fold_id,mc)
            fold[arm]=result
            logs[arm].extend(dict(row,arm=arm) for row in audit)
        folds.append(fold)
    return json_safe({'version':'v0.3-closed-bar-momentum-experiment.1','mode':'OFFLINE_EXPERIMENT_ONLY',
                      'data':dict(data,provenance_verified=False),'config':config,'provenance':provenance,
                      'walk_forward':folds[:-1],'final_holdout':folds[-1],
                      'walk_forward_pooled':{a:aggregate([f[a] for f in folds[:-1]],cfg) for a in ARMS},
                      'signal_logs':logs,'policy':'fixed hypothesis; disabled in standard V0.3; no automatic adoption',
                      'limitations':['Closed-bar momentum is not intrabar/tick momentum. No intra-candle data is present.',
                                     'No real-market data, probability calibration, profit or statistical advantage established.',
                                     'Arms are fully replayed with their own settled risk state; filtering an existing trade list would be invalid.',
                                     'Risk-state changes can allow a later candidate trade that control blocked; candidate trades need not be a subset.',
                                     'Each fold/arm resets virtual balance; pooled net is not a continuous equity curve.',
                                     'No threshold optimization, selected seeds, remote reviewers, broker, Telegram or cloud.']})


def write_result(report,out):
    out=Path(out)
    body={k:v for k,v in report.items() if k!='signal_logs'}
    body['audit']={a:{'file':f'{a}-signals.jsonl','records':len(report['signal_logs'][a])} for a in ARMS}
    serialized=json.dumps(body,indent=2,allow_nan=False)
    audits={a:''.join(json.dumps(row,sort_keys=True,allow_nan=False)+'\n' for row in report['signal_logs'][a]) for a in ARMS}
    out.mkdir(parents=True,exist_ok=False)
    (out/'report.json').write_text(serialized,encoding='utf-8')
    for arm in ARMS:
        (out/f'{arm}-signals.jsonl').write_text(audits[arm],encoding='utf-8')
    columns=['arm','fold','signal_id','signal_index','entry_index','exit_index','signal_available_at','entry_time','expiry_time','direction','entry','exit','outcome','pnl_units','balance_units']
    with (out/'trades.csv').open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=columns)
        writer.writeheader()
        for fold in report['walk_forward']+[report['final_holdout']]:
            for arm in ARMS:
                writer.writerows(dict(t,arm=arm,fold=fold['id']) for t in fold[arm]['ledger'])


def suite_html(suite):
    e=lambda v:escape(str(v))
    amount=lambda v:'N/A' if v is None else f'{Decimal(v):.4f}'
    rows=[]
    comparisons={'improved':0,'worsened':0,'unchanged':0,'not_comparable':0}
    for run in suite['runs']:
        for period in ('walk_forward_pooled','final_holdout'):
            control=run[period]['control_v03']['observed_expectancy_units_per_trade']
            candidate=run[period]['momentum_filter']['observed_expectancy_units_per_trade']
            status='not_comparable' if control is None or candidate is None else ('improved' if Decimal(candidate)>Decimal(control) else ('worsened' if Decimal(candidate)<Decimal(control) else 'unchanged'))
            comparisons[status]+=1
            for arm in ARMS:
                r=run[period][arm]
                rate='N/A' if r['win_rate_excluding_refunds'] is None else f"{r['win_rate_excluding_refunds']:.2%}"
                cells=(run['seed'],run['scenario'],period,arm,r['trades'],r['wins'],r['losses'],r['ties'],rate,r['net_units'],amount(r['observed_expectancy_units_per_trade']))
                rows.append('<tr>'+''.join(f'<td>{e(v)}</td>' for v in cells)+'</tr>')
    links=''.join(f"<li>Seed {run['seed']} · {e(run['scenario'])}: <a href=\"{e(run['folder'])}/report.json\">full fold report</a> · <a href=\"{e(run['folder'])}/trades.csv\">trade ledger</a> · <a href=\"{e(run['folder'])}/control_v03-signals.jsonl\">control evidence</a> · <a href=\"{e(run['folder'])}/momentum_filter-signals.jsonl\">momentum evidence</a></li>" for run in suite['runs'])
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>V0.3 · Closed-bar momentum experiment</title><style>*{{box-sizing:border-box}}body{{margin:0;background:#f4f5f2;color:#243335;font:16px/1.6 system-ui,sans-serif}}main{{max-width:1150px;margin:auto;padding:30px 24px}}h1{{font-size:28px;line-height:1.25}}h2{{font-size:21px}}.notice{{padding:18px;background:#fff0d7;border-left:4px solid #986324}}.scroll{{overflow:auto}}table{{border-collapse:collapse;width:100%;font-size:13px}}th,td{{text-align:left;padding:10px;white-space:nowrap;border-bottom:1px solid #ccd5ce}}section{{border-top:1px solid #c7cfca;padding-top:14px;margin-top:28px}}summary,a{{color:#206555}}summary{{cursor:pointer}}pre{{overflow:auto;max-height:480px;background:#e6ece7;padding:16px;font-size:12px}}p,li{{overflow-wrap:anywhere}}li{{margin:9px 0}}.tag{{font-size:13px;color:#206555}}code{{overflow-wrap:anywhere}}</style></head><body><main>
<div class="tag">QUOTEX AI SNIPER PRO / OFFLINE HYPOTHESIS / SYNTHETIC DATA</div><h1>Does a fixed closed-bar momentum filter help?</h1>
<p class="notice"><b>EXPERIMENTAL · SYNTHETIC ONLY · NOT INTRABAR MOMENTUM</b><br>The standard V0.3 policy remains unchanged. No verified advantage, winning probability or profit. No broker, orders, Telegram or cloud.</p>
<p lang="ar" dir="rtl">هاد التجربة كتقيس فرق الثمن بين إغلاق دابا وإغلاق قبل 3 شمعات، مقارنة بالتقلّب ATR. ماشي حركة الثمن بالثواني داخل الشمعة. كنقارنو نفس المحرك مع هاد الفلتر وبلا بيه، وبنفس شروط الاختبار، بلا اختيار غير النتائج المزيانة.</p>
<section><h2>Observed comparison, without selecting a winner</h2><p>Mean net units/trade: <b>{comparisons['improved']} cells improved, {comparisons['worsened']} worsened, {comparisons['unchanged']} unchanged, {comparisons['not_comparable']} not comparable.</b> A cell is one seed × cost scenario × evaluation period. These cells are dependent and synthetic; the counts are descriptive, not statistical evidence or independent replications. No consistent advantage is established. The filter stays experimental and disabled in standard V0.3.</p>
<p lang="ar" dir="rtl">حسب النتيجة لكل صفقة، تحسّن فـ{comparisons['improved']} مقارنات، تراجع فـ{comparisons['worsened']}، وبقا كيف كيف فـ{comparisons['unchanged']}. هاد المقارنات اصطناعية ومترابطة؛ ما كاينش دليل كافي باش نعتمدو الإضافة.</p></section>
<section><h2>Fixed protocol, published before the first run</h2><p>Three synthetic paths (seeds 17, 89, 2026), 1500 bars each. Movement threshold: 0.5 current ATR over 3 completed-bar intervals. Standard scenario: payout .80 / fee 0 / adverse entry 0 bps. Stress: payout .70 / fee .01 / adverse entry .5 bps. Both use 1-bar expiry and independent per-fold balances.</p>
<p>Each path: five walk-forward windows, followed by its separate final 20% holdout. Protocol, seeds and thresholds were fixed before evaluating these experiments. These are fresh synthetic paths, not an untouched real-market validation.</p>
<details><summary>Full frozen protocol and fingerprint</summary><pre>{e(json.dumps(suite['protocol'],indent=2))}</pre><p>Protocol SHA-256: <code>{e(suite['protocol_sha256'])}</code></p></details></section>
<section><h2>All seeds and both cost scenarios</h2><p>control_v03 = preserved V0.3. momentum_filter = V0.3 plus matching momentum direction. Every arm replays its own risk state; this is not a filtered copy of the control ledger. Units/trade include fees and refunded ties; N/A means no eligible trades. Smaller exposure is not better accuracy.</p>
<div class="scroll"><table><thead><tr><th>Synthetic seed</th><th>Cost scenario</th><th>Evaluation period</th><th>Arm</th><th>Trades</th><th>Wins</th><th>Losses</th><th>Refunds</th><th>Observed win fraction</th><th>Net virtual units</th><th>Units/trade</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div></section>
<section><h2>Complete evidence and ledgers</h2><ul>{links}</ul><p>Each detailed report records data/config/core-code/experiment-code hashes. Each evaluated bar is logged, including abstentions, momentum displacement, rate of change, original agent evidence and settled risk state.</p></section>
<section><h2>How to interpret this experiment</h2><p>Compare expectancy per trade as well as count and net units; six cost/path experiments do not constitute six independent real-market replications. Cost scenarios reuse the same underlying synthetic paths, and outcomes within a path are dependent. No significance or calibrated probability is claimed.</p><p>This experiment is disabled in the standard V0.3 signal flow. Its output does not automatically select a setting or promote a feature. Genuine licensed prices, prospective protocol, source fidelity and actual latency remain pending. Intrabar momentum requires appropriate timestamped intrabar data; it cannot be established from these OHLC files.</p></section></main></body></html>'''


def main(argv=None):
    parser=argparse.ArgumentParser(description='Offline closed-bar momentum ablation; does not change the standard V0.3 policy.')
    parser.add_argument('--csv',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--kind',choices=['synthetic','user-csv-unverified'],required=True)
    parser.add_argument('--source',required=True)
    parser.add_argument('--lookback-bars',type=int,default=3)
    parser.add_argument('--min-move-atr',type=float,default=.5)
    parser.add_argument('--expiry-bars',type=int,default=1)
    parser.add_argument('--step-seconds',type=int,default=60)
    for name,default in (('payout','.80'),('fee','0'),('adverse-bps','0')):
        parser.add_argument(f'--{name}',type=decimal_argument,default=Decimal(default))
    args=parser.parse_args(argv)
    try:
        cfg=Config(payout=args.payout,fee=args.fee,adverse_bps=args.adverse_bps,expiry_bars=args.expiry_bars,step_seconds=args.step_seconds)
        cfg.validate()
        candles,sha=load_csv(args.csv,cfg.step_seconds)
        report=compare(candles,cfg=cfg,mc=MomentumConfig(args.lookback_bars,args.min_move_atr),
                       data={'kind':args.kind,'source':args.source,'sha256':sha,'filename':args.csv.name})
        write_result(report,args.out)
        print(f'OFFLINE EXPERIMENT ONLY: wrote {args.out/"report.json"}')
        return 0
    except (ValueError,OSError,ArithmeticError,TypeError) as exc:
        print(f'Error: {exc}',file=sys.stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())
