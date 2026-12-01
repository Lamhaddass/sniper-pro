"""Execute ALL predeclared paths and scenarios; never overwrite an experiment."""

from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from experiments.momentum import ARMS,compare,suite_html,write_result
from experiments.momentum_agent import MomentumConfig
from sniper.__main__ import generate
from sniper.engine import Config,load_csv
from sniper.walkforward import WalkConfig


def run(out):
    root=Path(__file__).resolve().parents[1]
    protocol_path=root/'experiments/protocol.json'
    protocol=json.loads(protocol_path.read_text(encoding='utf-8'))
    fingerprint=sha256(protocol_path.read_bytes()).hexdigest()
    out=Path(out)
    out.mkdir(parents=True,exist_ok=False)
    # Persist protocol bytes before any experiment evaluation.
    (out/'protocol.json').write_bytes(protocol_path.read_bytes())
    (out/'data').mkdir()
    suite={'protocol':protocol,'protocol_sha256':fingerprint,'runs':[]}
    wc=WalkConfig(**protocol['walkforward'])
    mc=MomentumConfig(**protocol['momentum'])
    for seed in protocol['data']['seeds']:
        path=out/'data'/f'synthetic-seed{seed}.csv'
        generate(path,protocol['data']['bars_per_seed'],seed)
        bars,digest=load_csv(path,protocol['shared_assumptions']['step_seconds'])
        for scenario in protocol['scenarios']:
            cfg=Config(**{k:Decimal(v) if k in ('stake','initial_balance') else v for k,v in protocol['shared_assumptions'].items()},
                       payout=Decimal(scenario['payout']),fee=Decimal(scenario['fee']),adverse_bps=Decimal(scenario['adverse_bps']),expiry_bars=scenario['expiry_bars'])
            data={'kind':'synthetic','source':f'Gaussian/sine generator v1 seed{seed}; NOT MARKET DATA',
                  'sha256':digest,'filename':path.name,'suite_data_path':f'data/{path.name}'}
            report=compare(bars,cfg=cfg,wc=wc,mc=mc,data=data)
            folder=f'seed{seed}-{scenario["name"]}'
            write_result(report,out/folder)
            suite['runs'].append({'seed':seed,'scenario':scenario['name'],'folder':folder,'data_sha256':digest,
                                  'experiment_id':report['provenance']['experiment_id'],
                                  'walk_forward_pooled':report['walk_forward_pooled'],
                                  'final_holdout':{a:report['final_holdout'][a] for a in ARMS}})
    assert sha256(protocol_path.read_bytes()).hexdigest()==fingerprint
    (out/'suite.json').write_text(json.dumps(suite,indent=2,allow_nan=False),encoding='utf-8')
    (out/'report.html').write_text(suite_html(suite),encoding='utf-8')
    print(json.dumps({'output':str(out),'protocol_sha256':fingerprint,'runs':len(suite['runs'])}))


if __name__=='__main__':
    if len(sys.argv)!=2:
        raise SystemExit('Usage: python scripts/run_momentum_suite.py NEW_OUTPUT_DIRECTORY')
    run(sys.argv[1])
