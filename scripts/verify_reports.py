"""Independent artifact accounting/provenance audit. Run from the project folder."""

import csv
from dataclasses import fields
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sniper.engine import Config, load_csv, settle
from sniper.walkforward import code_digest, digest


def verify(folder):
    folder = Path(folder)
    root = Path(__file__).resolve().parents[1]
    report = json.loads((folder/'report.json').read_text(encoding='utf-8'))
    raw_cfg = report['config']['simulation']
    decimal_names = ('payout','stake','initial_balance','fee','adverse_bps')
    cfg = Config(**{f.name:D(raw_cfg[f.name]) if f.name in decimal_names else raw_cfg[f.name] for f in fields(Config)})
    bars, sha = load_csv(root/'data'/report['data']['filename'], cfg.step_seconds)
    assert sha == report['provenance']['data_sha256']
    assert code_digest() == report['provenance']['code_sha256']
    assert digest(report['config']) == report['provenance']['config_sha256']
    # provenance_verified is added by the report writer, not by the source declaration.
    source_data = {k:v for k,v in report['data'].items() if k!='provenance_verified'}
    p = {k:v for k,v in report['provenance'].items() if k!='run_id'}
    assert digest(dict(p,data=source_data)) == report['provenance']['run_id']
    logs = [json.loads(line) for line in (folder/'signals.jsonl').read_text(encoding='utf-8').splitlines()]
    audit = {l['signal_id']:l for l in logs}
    assert len(audit) == len(logs) == report['audit']['records']
    with (folder/'trades.csv').open(encoding='utf-8',newline='') as stream:
        exported = list(csv.DictReader(stream))
    count = 0
    for fold in report['walk_forward']+[report['final_holdout']]:
        assert fold['fit_end_exclusive']+fold['gap_bars']==fold['first_test_signal']
        assert fold['test_start']-1==fold['first_test_signal']
        model = fold['model']
        if model:
            snap = {k:v for k,v in model.items() if k!='model_sha256'}
            # Model snapshot hash uses the standard pretty-free JSON convention in ml.py.
            assert hashlib.sha256(json.dumps(snap,sort_keys=True,allow_nan=False).encode()).hexdigest()==model['model_sha256']
            assert model['training']['last_label_exit_index']<fold['fit_end_exclusive']
        for version in ('v02','v03'):
            r = fold[version]
            balance = peak = cfg.initial_balance
            dd = D(0)
            last_exit = -1
            for t in r['ledger']:
                count += 1
                assert t['entry_index']==t['signal_index']+1
                assert t['exit_index']==t['signal_index']+cfg.expiry_bars
                assert fold['test_start']<=t['entry_index']<=t['exit_index']<fold['test_end_exclusive']
                assert t['entry_index']>last_exit
                last_exit=t['exit_index']
                adjust=cfg.adverse_bps/10000
                entry=bars[t['entry_index']].open*(1+adjust if t['direction']=='UP' else 1-adjust)
                outcome,pnl=settle(t['direction'],entry,bars[t['exit_index']].close,cfg)
                assert entry==D(t['entry']) and outcome==t['outcome'] and pnl==D(t['pnl_units'])
                balance+=pnl
                peak=max(peak,balance)
                dd=max(dd,peak-balance)
                assert balance==D(t['balance_units'])
                log=audit[t['signal_id']]
                if version=='v03':
                    assert log['simulation_status']=='SIMULATED'
                    assert log['agents'][-1]['vote']==t['direction']
                else:
                    assert log['baseline_simulated'] and log['baseline_vote']==t['direction']
            assert balance-cfg.initial_balance==D(r['net_units'])
            assert dd==D(r['max_closed_trade_drawdown_units'])
            assert len(r['ledger'])==r['trades']
        fold_logs=[l for l in logs if l['fold']==fold['id']]
        assert len(fold_logs)==fold['test_end_exclusive']-fold['test_start']
        for log in fold_logs:
            assert log['signal_id']==digest({'run':report['provenance']['run_id'],'fold':fold['id'],'signal_index':log['signal_index']})
            assert log['model_sha256']==(model['model_sha256'] if model else None)
            assert log['data_sha256']==sha
            # Check the gate saw only already-settled P/L, never a pending outcome.
            risk=next(a for a in log['agents'] if a['agent']=='risk_gate')
            known=[t for t in fold['v03']['ledger'] if t['exit_index']<=log['signal_index']]
            expected=cfg.initial_balance+sum((D(t['pnl_units']) for t in known),D(0))
            assert D(risk['evidence']['balance_units'])==expected
    assert count==len(exported)
    print(json.dumps({'report':str(folder),'audit_records':len(logs),'trade_rows':count,'reconciliation':'PASS'}))


if __name__=='__main__':
    for folder in sys.argv[1:] or ['reports/v03-example','reports/v03-example-ml']:
        verify(folder)
