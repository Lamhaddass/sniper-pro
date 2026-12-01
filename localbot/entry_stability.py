"""Shadow evidence for unstable entries from rendered broker observations."""
from datetime import datetime
from math import isfinite


STABILITY_VERSION = 'entry-stability-1'
ENTRY_CANCELLATION_VERSION = 'pre-entry-cancellation-1'
ENTRY_SENSOR_STUDY_VERSION = 'pre-entry-evidence-1'
SAMPLE_WINDOW_SECONDS = 20
ENTRY_RECHECK_SECONDS = 8
MIN_CANCELLATION_LEAD_SECONDS = 2


def sampled_movement(samples, now, atr):
    if type(atr) not in (float, int) or not isfinite(atr) or atr<=0:
        return None
    prices=[(stamp,price) for stamp,price in samples if 0<=now-stamp<=SAMPLE_WINDOW_SECONDS]
    if len(prices)<7 or prices[-1][0]-prices[0][0]<8 or now-prices[-1][0]>3:
        return None
    if any(last[0]-first[0]>4 for first,last in zip(prices,prices[1:])):
        return None
    anchor=prices[0][1]
    moves=[]
    for _,price in prices[1:]:
        delta=(price-anchor)/atr
        if not isfinite(delta):
            return None
        if abs(delta)>=.03:
            moves.append(delta)
            anchor=price
    travel=sum(map(abs,moves))
    span=(max(p for _,p in prices)-min(p for _,p in prices))/atr
    if not all(map(isfinite,(travel,span))):
        return None
    flips=sum((first>0)!=(last>0) for first,last in zip(moves,moves[1:]))
    return {
        'basis':'sampled_observed_prices',
        'samples':len(prices), 'last_at':prices[-1][0], 'last_price':prices[-1][1],
        'seconds':round(prices[-1][0]-prices[0][0],2),
        'range_atr':round(span,4),
        'reversals':flips,'efficiency':round(abs(sum(moves))/travel,4) if travel else 0,
    }


def stability_trial(snapshot, view, now):
    data=snapshot.get('data') or {}
    binding=data.get('workspace_binding') or {}
    policy=snapshot.get('alert_policy') or {}
    chart=view.get('chart') or {}
    decision=snapshot.get('decision') or {}
    period=policy.get('duration_seconds')
    if (policy.get('version')!='1.2-balanced-fast' or policy.get('analysis_mode')!='indicators'
            or policy.get('entry_policy')!='next_minute' or period not in (60,300)
            or decision.get('vote') not in ('UP','DOWN') or data.get('kind')!='quotex-browser-observed'
            or (data.get('capture') or {}).get('synthetic') is not False
            or chart.get('state')!='observed' or not chart.get('fresh') or not chart.get('context_id')
            or binding.get('account_mode')!='real' or binding.get('step_seconds')!=period
            or any(binding.get(key)!=chart.get(key) for key in
                   ('context_id','account_mode','page_origin','asset','otc','step_seconds'))):
        return None
    entry=datetime.fromisoformat(snapshot['planned_entry_at'])
    if entry.utcoffset() is None or not 0<(entry-now).total_seconds()<=period:
        return None
    evidence=decision.get('evidence') or {}
    structures=(evidence.get('timeframe_confirmation') or {}).get('frames') or {}
    regime=(evidence.get('market_regime') or {}).get('state')
    separation=((snapshot.get('intelligence') or {}).get('trend') or {}).get('separation_atr')
    weak=(regime=='RANGE_OR_UNCLEAR' and (structures.get(str(period*3)) or {}).get('relation')=='opposed'
          and type(separation) in (float,int) and isfinite(separation) and 0<=separation<=.15)
    movement=fresh_movement(view,now)
    reasons=[]
    if weak:reasons.append('mixed_timeframes_in_range')
    if rapid_reversals(movement):reasons.append('rapid_price_reversals')
    source_close=(structures.get(str(period)) or {}).get('source_close')
    near_both=type(source_close) is int and all(
        (frame:=structures.get(str(seconds),{})).get('state')=='observed'
        and frame.get('source_close')==source_close//seconds*seconds
        and frame.get('relation')=='near_level' for seconds in (period*2,period*3))
    return {'version':STABILITY_VERSION,'decision':'wait' if reasons else 'keep' if movement else 'insufficient',
            'checked_at':now.isoformat(),'original_entry':entry.isoformat(),
            'reasons':reasons,'movement':movement,
            'cancellation_version':ENTRY_CANCELLATION_VERSION,'context_id':chart['context_id'],
            'wait_near_two_levels':bool(near_both and 'rapid_price_reversals' in reasons)}


def fresh_movement(view,now):
    movement=view.get('entry_movement')
    return movement if movement and 0<=now.timestamp()-movement['last_at']<=3 else None


def rapid_reversals(movement):
    return bool(movement and movement['range_atr']>=.50
                and movement['reversals']>=2 and movement['efficiency']<=.40)


def cancellation_recheck(recheck):
    movement = (recheck or {}).get('movement') or {}
    return (rapid_reversals(movement)
            and movement['reversals'] >= 4 and movement['efficiency'] <= .30)


def record_sensor_sample(trace, checked, seconds_left):
    """Keep distinct observations and score a two-observation alternative in shadow."""
    if checked is None:
        trace['missed_polls'] += 1
        return
    movement = checked['movement']
    samples = trace['samples']
    last_at = movement['last_at']
    if samples and last_at <= samples[-1]['last_at']:
        return
    triggered = seconds_left >= MIN_CANCELLATION_LEAD_SECONDS and cancellation_recheck(checked)
    previous = samples[-1] if samples else None
    if (triggered and previous and previous['triggered']
            and .8 <= last_at - previous['last_at'] <= 3):
        trace['shadow_repeated'] = True
    sample = {key:movement[key] for key in ('last_at','range_atr','reversals','efficiency')}
    sample.update(seconds_left=round(seconds_left,2),triggered=triggered)
    samples.append(sample)
    del samples[:-16]
    trace['observations'] += 1
    if triggered:
        trace['triggers'] += 1


def entry_recheck(row, views, now, *, repeat=False):
    trial=row.get('entry_stability_study')
    if (not trial or trial.get('version')!=STABILITY_VERSION
            or (trial.get('recheck') and not repeat) or row['state']!='PENDING'):
        return None
    seconds=(datetime.fromisoformat(row['entry_at'])-now).total_seconds()
    if not 0<seconds<=ENTRY_RECHECK_SECONDS:
        return None
    for view in views:
        chart=view.get('chart') or {}
        source=view.get('snapshot') or {}
        binding=(source.get('data') or {}).get('workspace_binding') or {}
        if (chart.get('state')!='observed' or not chart.get('fresh') or not chart.get('context_id')
                or not view.get('price_feed_connected') or chart.get('step_seconds')!=row.get('duration_seconds',60)
                or source.get('asset')!=row['asset'] or chart.get('account_mode')!=row['source_account_mode']
                or chart.get('page_origin')!=row.get('source_page_origin')
                or binding.get('context_id')!=chart.get('context_id')
                or (trial.get('context_id') and chart.get('context_id')!=trial['context_id'])
                or binding.get('source_scope')!=row.get('source_scope')):
            continue
        movement=fresh_movement(view,now)
        if movement:
            return {'checked_at':now.isoformat(),'seconds_before_entry':round(seconds,2),
                    'decision':'wait' if rapid_reversals(movement) else 'keep','movement':movement}
    return None
