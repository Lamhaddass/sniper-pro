"""Minute-aligned conditional schedules and virtual settlement. Never places orders."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal

MULTIPLIERS=(1,2)  # Each multiplier is relative to the original stake.
LEGACY_MULTIPLIERS=(1,2,3)
MAX_ALERT_AGE_SECONDS=10


def plan(entry,duration_seconds,vote,*,legacy=False):
    if not isinstance(entry,datetime) or entry.utcoffset()!=timedelta(0) or entry.second or entry.microsecond:raise ValueError('signal_minute_alignment_required')
    if type(duration_seconds) is not int or not 60<=duration_seconds<=86400*60 or duration_seconds%60:raise ValueError('signal_minute_alignment_required')
    if vote not in ('UP','DOWN','ABSTAIN'):raise ValueError('invalid_signal_vote')
    return [{'stage':i,'multiplier':multiplier,'vote':vote,'entry_at':(entry+timedelta(seconds=i*duration_seconds)).isoformat(),
             'expiry_at':(entry+timedelta(seconds=(i+1)*duration_seconds)).isoformat(),'condition':'initial_signal' if i==0 else 'previous_stage_loss'}
            for i,multiplier in enumerate(LEGACY_MULTIPLIERS if legacy else MULTIPLIERS)] if vote!='ABSTAIN' else []


def simulate(entry,duration_seconds,vote,candles,step_seconds,now,base_stake=Decimal('1'),payout=Decimal('.80')):
    """Idealized CSV/demo settlement: full closed bars only, stop at first non-loss.

    This is a separate hypothetical schedule, NOT the V0.3 strategy/backtest and
    NOT actual broker fills.
    """
    stages=plan(entry,duration_seconds,vote)
    if type(step_seconds) is not int or step_seconds<60 or step_seconds%60 or duration_seconds%step_seconds:raise ValueError('invalid_gale_bar_period')
    if now.utcoffset()!=timedelta(0):raise ValueError('invalid_gale_now')
    base_stake,payout=Decimal(str(base_stake)),Decimal(str(payout))
    if not base_stake.is_finite() or base_stake<=0 or not payout.is_finite() or not 0<payout<=1:raise ValueError('invalid_gale_costs')
    bars={}
    for bar in candles:
        if bar.timestamp.utcoffset()!=timedelta(0) or bar.timestamp.timestamp()%step_seconds or bar.timestamp in bars:raise ValueError('invalid_gale_candles')
        if any(not x.is_finite() or x<=0 for x in (bar.open,bar.high,bar.low,bar.close)) or not bar.low<=min(bar.open,bar.close)<=max(bar.open,bar.close)<=bar.high:raise ValueError('invalid_gale_candles')
        bars[bar.timestamp]=bar
    ledger=[];net=Decimal(0);state='abstain' if not stages else 'pending'
    for stage in stages:
        start=datetime.fromisoformat(stage['entry_at']);end=datetime.fromisoformat(stage['expiry_at'])
        if now<end:break
        needed=[start+timedelta(seconds=k*step_seconds) for k in range(duration_seconds//step_seconds)]
        if any(t not in bars for t in needed):state='missing_data';break
        first,last=bars[needed[0]].open,bars[needed[-1]].close
        outcome='refund' if first==last else 'win' if (last>first)==(vote=='UP') else 'loss'
        stake=base_stake*stage['multiplier'];profit=stake*payout if outcome=='win' else -stake if outcome=='loss' else Decimal(0);net+=profit
        ledger.append(dict(stage,outcome=outcome,stake=str(stake),profit=str(profit),cumulative_net=str(net)))
        if outcome!='loss':state=outcome;break
        state='exhausted' if stage is stages[-1] else 'pending'
    return {'basis':'hypothetical_completed_bars_only','execution_enabled':False,'state':state,'ledger':ledger,'net':str(net),'maximum_stake_loss':str(base_stake*sum(MULTIPLIERS)),'payout_assumption':str(payout)}
