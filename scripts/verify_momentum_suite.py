"""Independent file/hash/ledger/audit accounting for every frozen experiment arm."""

import csv
from dataclasses import fields
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from experiments.momentum import ARMS,experiment_code_digest
from sniper.__main__ import generate
from sniper.engine import Config,load_csv,settle
from sniper.intelligence import atr
from sniper.walkforward import code_digest,digest


def verify(out):
    out=Path(out)
    root=Path(__file__).resolve().parents[1]
    suite=json.loads((out/'suite.json').read_text(encoding='utf-8'))
    protocol=suite['protocol']
    assert (out/'protocol.json').read_bytes()==(root/'experiments/protocol.json').read_bytes()
    assert sha256((out/'protocol.json').read_bytes()).hexdigest()==suite['protocol_sha256']
    expected=[(seed,s['name']) for seed in protocol['data']['seeds'] for s in protocol['scenarios']]
    assert [(r['seed'],r['scenario']) for r in suite['runs']]==expected
    records=trades=0
    for run in suite['runs']:
        folder=out/run['folder']
        r=json.loads((folder/'report.json').read_text(encoding='utf-8'))
        scenario=next(s for s in protocol['scenarios'] if s['name']==run['scenario'])
        raw=r['config']['simulation']
        cfg=Config(**{f.name:D(raw[f.name]) if f.name in ('stake','initial_balance','payout','fee','adverse_bps') else raw[f.name] for f in fields(Config)})
        assert cfg.payout==D(scenario['payout']) and cfg.fee==D(scenario['fee']) and cfg.adverse_bps==D(scenario['adverse_bps'])
        assert cfg.expiry_bars==scenario['expiry_bars']
        assert r['config']['momentum']==protocol['momentum']
        assert r['config']['walkforward']==protocol['walkforward']
        data_path=out/r['data']['suite_data_path']
        bars,sha=load_csv(data_path,cfg.step_seconds)
        assert len(bars)==protocol['data']['bars_per_seed']
        with tempfile.TemporaryDirectory() as temp:
            copy=Path(temp)/'bars.csv'
            generate(copy,len(bars),run['seed'])
            assert copy.read_bytes()==data_path.read_bytes()
        p=r['provenance']
        assert p['data_sha256']==sha==run['data_sha256']
        assert p['core_code_sha256']==code_digest()
        assert p['experiment_code_sha256']==experiment_code_digest()
        assert p['code_sha256']==digest({'core':p['core_code_sha256'],'experiment':p['experiment_code_sha256']})
        assert p['config_sha256']==digest(r['config'])
        source={k:v for k,v in r['data'].items() if k!='provenance_verified'}
        assert p['experiment_id']==run['experiment_id']==digest(dict({k:v for k,v in p.items() if k!='experiment_id'},data=source))
        volatility=atr(bars,r['config']['agents']['atr_period'])
        with (folder/'trades.csv').open(encoding='utf-8',newline='') as stream:
            exported=list(csv.DictReader(stream))
        ledger_rows=[]
        for arm in ARMS:
            rows=[json.loads(line) for line in (folder/f'{arm}-signals.jsonl').read_text(encoding='utf-8').splitlines()]
            records+=len(rows)
            assert len(rows)==r['audit'][arm]['records']
            audit={a['signal_id']:a for a in rows}
            assert len(audit)==len(rows)
            run_id=digest({'experiment_id':p['experiment_id'],'arm':arm})
            for fold in r['walk_forward']+[r['final_holdout']]:
                result=fold[arm]
                balance=peak=cfg.initial_balance
                dd=D(0)
                last=-1
                for t in result['ledger']:
                    ledger_rows.append({k:str(v) for k,v in dict(t,arm=arm,fold=fold['id']).items()})
                    assert t['signal_index']+1==t['entry_index'] and t['signal_index']+cfg.expiry_bars==t['exit_index']
                    assert fold['test_start']<=t['entry_index']<=t['exit_index']<fold['test_end_exclusive']
                    assert t['entry_index']>last
                    last=t['exit_index']
                    adjustment=cfg.adverse_bps/10000
                    entry=bars[t['entry_index']].open*(1+adjustment if t['direction']=='UP' else 1-adjustment)
                    outcome,pnl=settle(t['direction'],entry,bars[t['exit_index']].close,cfg)
                    assert entry==D(t['entry']) and outcome==t['outcome'] and pnl==D(t['pnl_units'])
                    balance+=pnl
                    peak=max(peak,balance)
                    dd=max(dd,peak-balance)
                    assert balance==D(t['balance_units'])
                    assert audit[t['signal_id']]['simulation_status']=='SIMULATED'
                    assert audit[t['signal_id']]['agents'][-1]['vote']==t['direction']
                assert len(result['ledger'])==result['trades']
                assert D(result['net_units'])==balance-cfg.initial_balance
                assert D(result['max_closed_trade_drawdown_units'])==dd
                if result['trades']:
                    assert D(result['observed_expectancy_units_per_trade'])==D(result['net_units'])/result['trades']
                fold_rows=[a for a in rows if a['fold']==fold['id']]
                assert len(fold_rows)==fold['test_end_exclusive']-fold['test_start']
                for log in fold_rows:
                    s=log['signal_index']
                    assert log['signal_id']==digest({'run':run_id,'fold':fold['id'],'signal_index':s})
                    assert log['run_id']==run_id and log['data_sha256']==sha and log['code_sha256']==p['code_sha256']
                    known=[t for t in result['ledger'] if t['exit_index']<=s]
                    expected_balance=cfg.initial_balance+sum((D(t['pnl_units']) for t in known),D(0))
                    risk=next(a for a in log['agents'] if a['agent']=='risk_gate')
                    assert D(risk['evidence']['balance_units'])==expected_balance
                    if arm=='momentum_filter':
                        m=next(a for a in log['agents'] if a['agent']=='experimental_momentum')
                        lookback=protocol['momentum']['lookback_bars']
                        expected_move=(float(bars[s].close)-float(bars[s-lookback].close))/volatility[s]
                        assert m['evidence']['displacement_atr']==expected_move
                        if log['simulation_status']=='SIMULATED':
                            assert m['vote']==log['agents'][-1]['vote']
                if fold['id']=='final-holdout':
                    assert run['final_holdout'][arm]==result
            pooled=r['walk_forward_pooled'][arm]
            assert run['walk_forward_pooled'][arm]==pooled
            assert D(pooled['net_units'])==sum((D(f[arm]['net_units']) for f in r['walk_forward']),D(0))
            assert pooled['trades']==sum(f[arm]['trades'] for f in r['walk_forward'])
        assert sorted(exported,key=lambda t:(t['arm'],t['fold'],int(t['entry_index'])))==sorted(ledger_rows,key=lambda t:(t['arm'],t['fold'],int(t['entry_index'])))
        trades+=len(exported)
    result={'suite':str(out),'runs':len(suite['runs']),'audit_records':records,'trade_rows':trades,'reconciliation':'PASS'}
    print(json.dumps(result))
    return result


if __name__=='__main__':
    verify(sys.argv[1] if len(sys.argv)>1 else 'reports/momentum-experiment')
