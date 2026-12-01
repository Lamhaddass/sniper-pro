"""Multi-timeframe context and shared alert confirmation."""
from datetime import datetime
from math import isfinite

from .ai_trading import closed_bars, parse_rows
from .manual_candle_context import candle_context

OPPOSING_CONTEXT = frozenset(('opposed','near_level','unconfirmed_break','rejected_level'))

def context_period(period):
    return 1800 if period==300 else 300


def shallow_extended_break(timing):
    travel,depth=(timing.get(key) for key in ('travel_to_range','break_to_range'))
    return (all(type(value) in (int,float) and isfinite(value) for value in (travel,depth))
            and travel>=2.75 and 0<=depth<=.35)


def shallow_breakout_reason(decision, frames, source_close, base=60):
    """Detect a shallow breakout with an extended move or a disputed level."""
    timing = frames[str(base)].get('entry_timing') or {}
    depth = timing.get('break_to_range')
    if type(depth) not in (int, float) or not 0 <= depth <= .35:
        return None
    direction = decision['vote']
    evidence = decision.get('evidence') or {}
    pattern = evidence.get('pattern') or {}
    breakout = 'resistance_breakout' if direction == 'UP' else 'support_breakdown'
    if ((evidence.get('candle') or {}).get('vote') != direction
            or pattern.get('vote') != direction or breakout not in (pattern.get('reasons') or ())):
        return None
    if shallow_extended_break(timing):
        return 'extended_shallow_breakout'
    for period in (base*2, base*3):
        frame = frames.get(str(period)) or {}
        if (frame.get('state') == 'observed'
                and frame.get('source_close') == source_close // period * period
                and frame.get('relation') in ('unconfirmed_break', 'rejected_level')):
            return 'shallow_breakout_without_confirmation'
    return None


def opposing_range_frames(decision, frames, source_close, base=60):
    evidence = decision.get('evidence') or {}
    if (evidence.get('market_regime') or {}).get('state') != 'RANGE_OR_UNCLEAR':
        return False
    if (evidence.get('candle') or {}).get('vote') == decision['vote']:
        return False
    if (evidence.get('pattern') or {}).get('vote') == decision['vote']:
        return False
    return all(
        (frame := frames.get(str(period), {})).get('state') == 'observed'
        and frame.get('source_close') == source_close // period * period
        and frame.get('relation') == 'opposed'
        for period in (base*2, base*3)
    )


def minute_entry_timing(recent, average, support, resistance):
    """Distinguish a fresh impulse from a shallow level break after a long move."""
    last, previous = recent[-1], recent[-2]
    side = 1 if last[4] > last[1] else -1 if last[4] < last[1] else 0
    if not side or average <= 0:
        return {'state':'neutral','direction':'ABSTAIN'}
    direction = 'UP' if side > 0 else 'DOWN'
    level = resistance if side > 0 else support
    edge = last[2] if side > 0 else last[3]
    swing = (min(b[3] for b in recent[-8:-1]) if side > 0
             else max(b[2] for b in recent[-8:-1]))
    travel = side*(last[4]-swing)/average
    break_depth = side*(last[4]-level)/average
    wick = side*(edge-last[4])/average
    body = side*(last[4]-last[1])/average
    previous_body = side*(previous[4]-previous[1])/average
    prior_pullback = any(side*(b[4]-b[1]) <= -.20*average for b in recent[-5:-1])
    state = 'neutral'
    if prior_pullback and travel >= 2.75 and 0 <= break_depth <= .35 and wick >= .30:
        state = 'late_extension'
    elif .65 <= body and .35 <= previous_body and wick <= .20 and travel < 2.5:
        state = 'fresh_impulse'
    return {'state':state,'direction':direction if state!='neutral' else 'ABSTAIN',
            'travel_to_range':round(travel,3),'break_to_range':round(break_depth,3),
            'wick_to_range':round(wick,3)}


def radar_timeframes(source, view, now, direction):
    period=(view.get('chart') or {}).get('step_seconds')
    rows=view.get('observed_chart') or source.get('chart') or []
    cutoff=int(now.timestamp())
    indexed=parse_rows(rows,period,cutoff) if period in (60,120,180,300) else {}
    result={}
    side={'UP':1,'DOWN':-1}.get(direction,0)
    reference=indexed[max(indexed)][3] if indexed else None
    targets=(60,120,180,300,600,900,1800) if period==300 else (60,120,180,300)
    for target in targets:
        bars=closed_bars(indexed,period,target,cutoff) if indexed and target%period==0 else []
        if len(bars)<10 or bars[-1][0]+target!=cutoff//target*target:
            result[str(target)]={'state':'warming_up','bars':len(bars)}
            continue
        recent=bars[-10:]
        close=recent[-1][4]
        previous=recent[:-1]
        support=min(b[3] for b in previous)
        resistance=max(b[2] for b in previous)
        average=sum(max(b[2]-b[3],abs(b[2]-a[4]),abs(b[3]-a[4]))
                    for a,b in zip(recent,recent[1:]))/9
        travel=close-recent[-6][4]
        trend='UP' if average>0 and travel>=.65*average else 'DOWN' if average>0 and travel<=-.65*average else 'NEUTRAL'
        relation='aligned' if direction==trend and side else 'opposed' if trend not in ('NEUTRAL',direction) and side else 'neutral'
        level=resistance if side==1 else support
        distance=side*(level-reference)
        latest=recent[-1]
        edge=latest[2] if side==1 else latest[3]
        rejected=(average>0 and side and side*(edge-level)>=-.15*average
                  and side*(close-level)<=0 and side*(edge-close)>=.35*average
                  and side*(close-latest[1])<=-.15*average)
        if rejected:
            relation='rejected_level'
        elif average and side and 0<=distance<.3*average:
            relation='near_level'
        elif average and side and distance<0 and side*(close-level)<=0:
            relation='unconfirmed_break'
        result[str(target)]={'state':'observed','direction':trend,'relation':relation,
                             'support':support,'resistance':resistance,
                             'source_close':bars[-1][0]+target,'bars':len(bars)}
        if target==60 or target==period==300:
            result[str(target)]['entry_timing']=minute_entry_timing(recent,average,support,resistance)
            policy = source.get('alert_policy') or {}
            if policy.get('version') == '1.2-balanced-fast' and policy.get('duration_seconds') == target:
                context = candle_context(recent, result[str(target)]['source_close'], direction, target)
                if context:
                    result[str(target)]['manual_candle_context'] = context
    return result


def confirm_minute_signal(snapshot, view, now):
    """Confirm each signal from its own closed candles and optional higher context."""
    decision=snapshot.get('decision') or {}
    direction=decision.get('vote')
    period=(snapshot.get('alert_policy') or {}).get('duration_seconds',
                                                  (snapshot.get('assumptions') or {}).get('step_seconds'))
    if period not in (60,300):
        return snapshot
    base,higher=str(period),str(context_period(period))
    directional=direction in ('UP','DOWN')

    data=snapshot.get('data') or {}
    binding=data.get('workspace_binding') or {}
    chart=view.get('chart') or {}
    frames={}
    same_minute=False
    shadow_breakout=None
    frame=base
    cause='waiting'
    asset=chart.get('asset')
    name=asset+(' (OTC)' if chart.get('otc') else '') if asset else None
    if (chart.get('fresh') is True and chart.get('state')=='observed'
            and chart.get('step_seconds')==period and chart.get('account_mode') in ('real','demo')
            and chart.get('context_id') and chart.get('page_origin')
            and name==snapshot.get('asset') and data.get('kind')=='quotex-browser-observed'
            and (data.get('capture') or {}).get('synthetic') is False
            and binding.get('step_seconds')==period
            and all(binding.get(k)==chart.get(k) for k in ('context_id','asset','otc','account_mode','page_origin'))):
        frames=radar_timeframes(snapshot,view,now,direction)
        try:
            source_close=datetime.fromisoformat(snapshot['available_at'])
            same_minute=(source_close.tzinfo is not None
                         and frames[base].get('source_close')==source_close.timestamp())
        except (ValueError,TypeError,KeyError):
            same_minute=False
        if same_minute and directional:
            cause=frames[base].get('relation','waiting')
            context=frames[higher]
            if context.get('relation') in OPPOSING_CONTEXT:
                frame=higher
                cause=context['relation']
            timing=frames[base]['entry_timing']
            if cause=='aligned' and timing['state']=='late_extension' and timing['direction']==direction:
                cause='late_extension'
            policy = snapshot.get('alert_policy') or {}
            if (cause == 'aligned' and binding.get('account_mode') == 'real'
                    and policy.get('version') == '1.2-balanced-fast'
                    and policy.get('analysis_mode') == 'indicators'
                    and policy.get('entry_policy') == 'next_minute'):
                if opposing_range_frames(decision, frames, frames[base]['source_close'], period):
                    cause = 'range_with_opposing_m2_m3' if period==60 else 'range_with_opposing_m10_m15'
                elif binding.get('source_scope') is None:
                    shadow_breakout = shallow_breakout_reason(decision, frames, frames[base]['source_close'], period)
            if (cause=='aligned' and binding.get('source_scope') is None
                    and (snapshot.get('alert_policy') or {}).get('version')=='1.2-balanced-fast'
                    and shallow_extended_break(timing)
                    and all(frames.get(k,{}).get('state')=='observed' and frames[k].get('relation')=='neutral'
                            for k in (str(period*3),higher))):
                cause='late_extension'
    timing=frames.get(base,{}).get('entry_timing') if same_minute else None

    confirmation={'state':'no_candidate' if not directional else 'confirmed' if cause=='aligned' else 'blocked',
                  'candidate':direction,'frame':frame,'cause':cause,'frames':frames}
    evidence={**(decision.get('evidence') or {}),'timeframe_confirmation':confirmation}
    if shadow_breakout:
        evidence['chart_breakout_study'] = shadow_breakout
    if timing:
        evidence['entry_timing']=timing
    if same_minute and frames[base].get('manual_candle_context'):
        evidence['manual_candle_context'] = frames[base]['manual_candle_context']
    five=frames.get('300',{'state':'unavailable'})
    evidence['five_minute_context']={**five,'vote':'ABSTAIN' if five.get('direction') in (None,'NEUTRAL') else five['direction']}
    guarded={**decision,'evidence':evidence}
    if directional and cause!='aligned':
        guarded.update(vote='ABSTAIN',reasons=[*(decision.get('reasons') or []),'alert_timeframe_confirmation'])
    return {**snapshot,'decision':guarded}
