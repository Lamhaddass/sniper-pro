"""Experimental replay; parity-tested against the frozen V0.3 simulator.

Separate replay preserves all original runtime bytes and their report provenance.
It reuses V0.3 agents/settlement, and recomputes risk state independently per arm.
"""

from collections import Counter
from datetime import timedelta
from decimal import Decimal

from sniper.engine import settle
from sniper.intelligence import RiskState, local_agents
from sniper.walkforward import digest, expectancy
from .momentum_agent import MomentumAgent, filter_decision


def replay(candles, features, cfg, ac, start, end, provenance, fold_id, momentum_config=None):
    cfg.validate()
    ac.validate()
    if not 1<=start<end<=len(candles) or len(features)!=len(candles):
        raise ValueError('invalid replay bounds')
    state = RiskState(cfg.initial_balance, cfg.initial_balance)
    ledger, logs = [], []
    statuses = Counter()
    pending = None
    max_dd = Decimal(0)
    momentum_agent = MomentumAgent(momentum_config) if momentum_config else None

    def resolve(position):
        nonlocal max_dd
        e,x = position['entry_index'],position['exit_index']
        adjustment=cfg.adverse_bps/10000
        entry=candles[e].open*(1+adjustment if position['direction']=='UP' else 1-adjustment)
        outcome,pnl=settle(position['direction'],entry,candles[x].close,cfg)
        state.balance+=pnl
        state.peak=max(state.peak,state.balance)
        max_dd=max(max_dd,state.peak-state.balance)
        state.loss_streak=state.loss_streak+1 if outcome=='LOSS' else 0
        if state.loss_streak>=ac.max_loss_streak:
            state.cooldown_until=x+ac.cooldown_bars+1
            state.loss_streak=0
        ledger.append(dict(position,signal_available_at=candles[e].timestamp.isoformat(),
                           entry_time=candles[e].timestamp.isoformat(),expiry_time=(candles[x].timestamp+timedelta(seconds=cfg.step_seconds)).isoformat(),
                           entry=str(entry),exit=str(candles[x].close),outcome=outcome,pnl_units=str(pnl),balance_units=str(state.balance)))

    for e in range(start,end):
        s=e-1
        if pending is not None and pending['exit_index']<=s:
            resolve(pending)
            pending=None
        results=local_agents(features[s],cfg,ac,state)
        if momentum_agent:
            momentum=momentum_agent.evaluate(features[s])
            results += [momentum,filter_decision(results[-1],momentum)]
        decision=results[-1]
        signal_id=digest({'run':provenance['run_id'],'fold':fold_id,'signal_index':s})
        status='ABSTAIN'
        if decision.vote in ('UP','DOWN'):
            x=e+cfg.expiry_bars-1
            if x>=end:
                status='INCOMPLETE_EXPIRY'
            else:
                status='SIMULATED'
                pending={'signal_id':signal_id,'signal_index':s,'entry_index':e,'exit_index':x,'direction':decision.vote}
                state.blocked_until_entry=x+1
        statuses[status]+=1
        logs.append({'signal_id':signal_id,'run_id':provenance['run_id'],'fold':fold_id,'signal_index':s,
                     'available_at':candles[e].timestamp.isoformat(),'data_sha256':provenance['data_sha256'],
                     'config_sha256':provenance['config_sha256'],'code_sha256':provenance['code_sha256'],
                     'model_sha256':None,'agents':[a.json() for a in results],'simulation_status':status})
    if pending is not None:
        resolve(pending)
    wins=sum(t['outcome']=='WIN' for t in ledger)
    losses=sum(t['outcome']=='LOSS' for t in ledger)
    return expectancy({'start_index':start,'end_index_exclusive':end,'start_time':candles[start].timestamp.isoformat(),
                       'end_time_exclusive':(candles[end-1].timestamp+timedelta(seconds=cfg.step_seconds)).isoformat(),
                       'trades':len(ledger),'wins':wins,'losses':losses,'ties':len(ledger)-wins-losses,
                       'win_rate_excluding_refunds':wins/(wins+losses) if wins+losses else None,
                       'net_units':str(state.balance-cfg.initial_balance),'ending_balance_units':str(state.balance),
                       'max_closed_trade_drawdown_units':str(max_dd),'evaluation_bars':end-start,
                       'signal_coverage':len(ledger)/(end-start),'statuses':dict(statuses),'ledger':ledger},cfg),logs
