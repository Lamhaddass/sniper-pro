"""Completed-file analysis and reproducible, separate latest-bar evidence."""

from dataclasses import asdict
from datetime import datetime,timedelta,timezone
from decimal import Decimal,InvalidOperation
from hashlib import sha256
import json
from pathlib import Path

from experiments.momentum_agent import MomentumAgent,MomentumConfig,add_momentum_features
from sniper.engine import Config,load_csv
from sniper.intelligence import AgentConfig,RiskState,build_features,local_agents
from sniper.ml import train_local
from sniper.research_cli import write_report
from sniper.walkforward import WalkConfig,code_digest,digest,json_safe,walk_forward
from . import __version__

MAX_CSV_BYTES=2_000_000
MAX_BARS=5000
CORE_ROOT=Path(__file__).resolve().parents[1]


def app_digest():
    root=Path(__file__).parent
    return digest({p.relative_to(root).as_posix():sha256(p.read_bytes()).hexdigest()
                   for p in sorted(root.rglob('*')) if p.is_file() and p.suffix in ('.py','.html','.css','.js')})


def validate_request(payload):
    if not isinstance(payload,dict):
        raise ValueError('request_must_be_object')
    allowed={'demo','csv','kind','source','asset','config','ml','backtest','completed_bars_confirmed'}
    if set(payload)-allowed:
        raise ValueError('unknown_request_field')
    for key in ('demo','ml','backtest','completed_bars_confirmed'):
        if key in payload and type(payload[key]) is not bool:
            raise ValueError(f'{key}_must_be_boolean')
    demo=payload.get('demo',False)
    config=payload.get('config',{})
    if not isinstance(config,dict) or set(config)-{'payout','fee','adverse_bps','expiry_bars','step_seconds'}:
        raise ValueError('invalid_configuration')
    values={}
    for key in ('payout','fee','adverse_bps'):
        if key in config:
            if isinstance(config[key],bool) or not isinstance(config[key],(str,int,float)):
                raise ValueError('invalid_configuration')
            try:
                values[key]=Decimal(str(config[key]))
            except InvalidOperation as exc:
                raise ValueError('invalid_configuration') from exc
    for key in ('expiry_bars','step_seconds'):
        if key in config:
            if type(config[key]) is not int:
                raise ValueError('invalid_configuration')
            values[key]=config[key]
    cfg=Config(**values)
    cfg.validate()
    if cfg.expiry_bars>60 or cfg.step_seconds>86400:
        raise ValueError('configuration_outside_local_limits')
    # The bundled generator is exactly one-minute bars; never relabel its interval.
    if demo and cfg.step_seconds!=60:
        raise ValueError('demo_interval_is_60_seconds')
    if demo:
        content=(CORE_ROOT/'data/synthetic-seed42.csv').read_text(encoding='utf-8')
        data={'kind':'synthetic','source':'Bundled Gaussian/sine generator v1 seed42; NOT market data','asset':'DEMO-SEED42'}
    else:
        if payload.get('completed_bars_confirmed') is not True:
            raise ValueError('confirm_completed_bars')
        if payload.get('kind')!='user-csv-unverified':
            raise ValueError('upload_kind_must_be_unverified')
        content=payload.get('csv')
        if not isinstance(content,str) or not content.strip():
            raise ValueError('csv_required')
        data={}
        for key,limit in (('source',500),('asset',100)):
            value=payload.get(key)
            if not isinstance(value,str) or not value.strip() or len(value)>limit or any(ord(c)<32 and not (key=='source' and c in '\n\t') for c in value):
                raise ValueError(f'{key}_required')
            data[key]=value.strip()
        data['kind']='user-csv-unverified'
    if len(content.encode('utf-8'))>MAX_CSV_BYTES:
        raise ValueError('csv_too_large')
    return cfg,content,data


def snapshot(candles,cfg,ac,data,ml_enabled=False,now=None,*,frames=None):
    if not candles:
        raise ValueError('empty_csv')
    now=now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('now_must_be_timezone_aware')
    available=candles[-1].timestamp+timedelta(seconds=cfg.step_seconds)
    if available>now:
        raise ValueError('forming_or_future_candle')
    if frames is None:frames=build_features(candles,cfg,ac)
    last=len(candles)-1
    fit_end=last-WalkConfig().gap_bars
    model=train_local(candles[:fit_end],frames[:fit_end],cfg,fit_end) if ml_enabled and fit_end>0 else None
    state=RiskState(cfg.initial_balance,cfg.initial_balance)
    agents=local_agents(frames[-1],cfg,ac,state,model,ml_enabled)
    momentum_frame=add_momentum_features(candles,frames,MomentumConfig())[-1]
    momentum=MomentumAgent().evaluate(momentum_frame)
    age=max(0.,(now-available).total_seconds())
    freshness='historical' if age>max(120,cfg.step_seconds*2) else 'recent_unverified'
    provenance={'input_sha256':data['sha256'],'config_sha256':digest({'simulation':asdict(cfg),'agents':asdict(ac),'ml':ml_enabled}),
                'core_code_sha256':code_digest(),'app_code_sha256':app_digest()}
    if data.get('workspace_binding'):provenance['workspace_binding_sha256']=digest(data['workspace_binding'])
    signal_id=digest(dict(provenance,signal_index=last))
    chart=[]
    for i in range(max(0,len(candles)-60),len(candles)):
        c=candles[i]
        chart.append({'index':i,'time':c.timestamp.isoformat(),'open':str(c.open),'high':str(c.high),'low':str(c.low),'close':str(c.close),
                      'ema_fast':frames[i]['ema_fast'],'ema_slow':frames[i]['ema_slow']})
    return json_safe({'version':__version__,'mode':'LOCAL_CSV_ANALYSIS_ONLY','asset':data['asset'],
                      'decision':agents[-1].json(),'agents':[a.json() for a in agents],
                      'momentum_experiment':dict(momentum.json(),affects_decision=False),
                      'signal_index':last,'signal_id':signal_id,'available_at':available.isoformat(),
                      'last_bar_open_at':candles[-1].timestamp.isoformat(),'analyzed_at':now.isoformat(),
                      'freshness':freshness,'age_seconds':age,'actionable':False,'execution_enabled':False,
                      'data':dict(data,provenance_verified=False),'bars':len(candles),
                      'risk_state_basis':'fresh virtual account for independent last-bar analysis; not a broker account or replay portfolio',
                      'model':model.snapshot() if model else None,'ml_enabled':ml_enabled,'provenance':provenance,
                      'chart':chart,'assumptions':json_safe(asdict(cfg))})


def analyze(payload,run_dir,now=None,binding=None):
    cfg,content,data=validate_request(payload)
    run_dir=Path(run_dir)
    run_dir.mkdir(parents=True,exist_ok=False)
    input_path=run_dir/'input.csv'
    input_path.write_bytes(content.encode('utf-8'))
    candles,sha=load_csv(input_path,cfg.step_seconds)
    if len(candles)>MAX_BARS:
        raise ValueError('too_many_bars')
    data.update(sha256=sha,filename='input.csv')
    if binding:data['workspace_binding']=binding
    ac=AgentConfig()
    result=snapshot(candles,cfg,ac,data,payload.get('ml',False),now)
    (run_dir/'snapshot.json').write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8')
    backtest={'status':'not_requested'}
    if payload.get('backtest',True):
        wc=WalkConfig(ml_enabled=payload.get('ml',False))
        try:
            wc.validate(len(candles),cfg,ac)
        except ValueError:
            backtest={'status':'not_enough_history'}
        else:
            report=walk_forward(candles,cfg,ac,wc,{k:v for k,v in data.items() if k!='asset'})
            write_report(report,run_dir/'backtest')
            final=report['final_holdout']
            backtest={'status':'complete','final_holdout':{v:{k:r for k,r in final[v].items() if k!='ledger'} for v in ('v02','v03')},
                      'walk_forward_pooled':report['walk_forward_pooled'],'holdout_start':report['holdout_start'],
                      'data_kind':data['kind']}
    return {'snapshot':result,'backtest':backtest}
