"""Causal policy replay for V0.4; historical OHLC cannot verify live delivery/fills."""
import argparse,json
from pathlib import Path
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from sniper.engine import Config,load_csv,signals,settle
from sniper.intelligence import AgentConfig,RiskState,local_agents
from sniper.ml import vector
from .market_intelligence import analyze,_model
from .alert_policy import evaluate,DEFAULT_POLICY
from sniper.intelligence import build_features


def replay(candles,duration=60,payout=Decimal('.80')):
    if duration not in (60,300):raise ValueError('expiry_must_be_1m_or_5m')
    if len(candles)<420:raise ValueError('at_least_420_bars_required')
    if any((b.timestamp-a.timestamp).total_seconds()!=60 for a,b in zip(candles,candles[1:])):raise ValueError('1m_contiguous_closed_bars_required')
    cfg=Config(payout=payout);cfg.validate();horizon=duration//60
    # Chronological folds; final20% untouched by parameter selection. Model frozen
    # per fold, with25-bar validation tail plus5-bar embargo before its boundary.
    final=int(len(candles)*.8);bounds=[(s,min(s+200,final),'walk_forward') for s in range(300,final,200)]+[(final,len(candles),'final_holdout')]
    frames=build_features(candles,cfg,AgentConfig());original=signals(candles,cfg);folds=[]
    for start,end,kind in bounds:
        model=_model(candles[:start-5],frames[:start-5],horizon)
        rows={name:[] for name in ('v02_ema_rsi_delayed','v04_research','v04_research_ml')};blocked={name:start for name in rows}
        for s in range(start,end-horizon-1):
            prefix=candles[max(0,s-499):s+1];now=candles[s].timestamp+timedelta(minutes=1)
            intelligence=analyze(prefix,60,now,False)
            if model:intelligence['models']={str(duration):{'vote':model.evaluate(frames[s]).vote}}
            agents=local_agents(frames[s],cfg,AgentConfig(),RiskState(cfg.initial_balance,cfg.initial_balance),None,False)
            source={'asset':'REPLAY','signal_id':str(s),'agents':[a.json() for a in agents],'available_at':now.isoformat(),'assumptions':{'step_seconds':60},'intelligence':intelligence}
            config=dict(DEFAULT_POLICY,duration_seconds=duration,analysis_mode='research',entry_policy='next_minute',watchlist=['*'])
            votes={'v02_ema_rsi_delayed':original[s],'v04_research':evaluate(source,config)['decision']['vote'],'v04_research_ml':evaluate(source,dict(config,ml_enabled=True))['decision']['vote']}
            entry=s+2;expiry=entry+horizon-1
            for name,vote in votes.items():
                if vote not in ('UP','DOWN') or entry<blocked[name]:continue
                outcome,net=settle(vote,candles[entry].open,candles[expiry].close,cfg);blocked[name]=expiry+1
                rows[name].append({'signal_index':s,'entry_index':entry,'exit_index':expiry,'direction':vote,'outcome':outcome,'net_units':str(net)})
        summary={}
        for name,trades in rows.items():
            net=sum((Decimal(t['net_units']) for t in trades),Decimal(0));summary[name]={'trades':len(trades),'wins':sum(t['outcome']=='WIN' for t in trades),'losses':sum(t['outcome']=='LOSS' for t in trades),'ties':sum(t['outcome']=='TIE' for t in trades),'net_units':str(net),'units_per_trade':str(net/len(trades)) if trades else None}
        folds.append({'kind':kind,'start':start,'end_exclusive':end,'ml_training':model.training if model else None,'summary':summary,'trades':rows})
    return {'version':'v04-protocol-replay-1','duration_seconds':duration,'payout_assumption':str(payout),'break_even_decisive':str(Decimal(1)/(1+payout)),
            'entry_delay_bars':2,'fee_assumption':'0','adverse_bps_assumption':'0','delivery_and_fills_verified':False,'calibrated_probability':False,'edge_demonstrated':False,
            'protocol':'Same non-overlapping settlement, next-minute prospective entry s+2, no cross-fold settlements. Per-fold frozen ML fit on earlier prefix only. No parameter optimization. Fresh virtual risk per independent observation, not a continuous portfolio. No GALES.',
            'baseline':'Original V0.2 EMA/RSI rules, evaluated with V0.4 delayed entry; NOT a rerun of original V0.2 immediate-entry totals.',
            'limitations':['Synthetic fixtures establish plumbing only.','OHLC replay assumes executable open prices; cannot establish live execution or Telegram arrival.','Zero fees and fixed payout are research assumptions.','Research heuristics are correlated, not independent statistical evidence.'], 'folds':folds}


def main():
    p=argparse.ArgumentParser();p.add_argument('--csv',type=Path,required=True);p.add_argument('--kind',choices=['synthetic','user-csv-unverified'],required=True);p.add_argument('--duration',type=int,default=60);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    candles,digest=load_csv(a.csv,60);value=replay(candles,a.duration);value['data']={'kind':a.kind,'input_sha256':digest,'rows':len(candles),'independently_verified':False}
    a.out.parent.mkdir(parents=True,exist_ok=True)
    with a.out.open('x',encoding='utf-8') as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps({'output':str(a.out),'kind':a.kind,'folds':len(value['folds']),'edge_demonstrated':False}))

if __name__=='__main__':main()
