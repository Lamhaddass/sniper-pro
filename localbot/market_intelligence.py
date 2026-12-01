"""Causal candle/indicator evidence. Forming candles never decide a signal."""
from datetime import timedelta
from decimal import Decimal
from math import isfinite,sqrt
from datetime import datetime,timezone
from sniper.intelligence import build_features,AgentConfig
from sniper.engine import Config
from sniper.ml import LocalModel,vector


def _model(candles,features,horizon,delay=2):
    end=len(candles)-25
    if end<80:return None
    examples=[]
    for i in range(end-delay-horizon+1):
        x=vector(features[i]);entry=i+delay;exit_index=entry+horizon-1
        if x is None:continue
        movement=candles[exit_index].close-candles[entry].open
        if movement:examples.append((i,x,'UP' if movement>0 else 'DOWN',exit_index))
    if len(examples)<40 or {e[2] for e in examples}!={'UP','DOWN'}:return None
    means=tuple(sum(e[1][j] for e in examples)/len(examples) for j in range(5))
    scales=tuple(sqrt(sum((e[1][j]-means[j])**2 for e in examples)/len(examples)) or 1. for j in range(5))
    centroids={}
    for label in ('UP','DOWN'):
        group=[e for e in examples if e[2]==label]
        centroids[label]=tuple(sum((e[1][j]-means[j])/scales[j] for e in group)/len(group) for j in range(5))
    training={'algorithm':'standardized-centroid-delayed-entry-v1','fit_end_exclusive':end,'samples':len(examples),
              'last_label_exit_index':max(e[3] for e in examples),'entry_delay_bars':delay,'expiry_bars':horizon,
              'scaler_fit':'training_prefix_only','embargo_bars':5,'calibrated':False}
    return LocalModel(means,scales,centroids['UP'],centroids['DOWN'],training)


def analyze(candles,period,now,include_models=True,*,frames=None):
    """Only completed OHLC enters features/models. No retrospective tuning."""
    if not candles or any(c.timestamp+timedelta(seconds=period)>now for c in candles):raise ValueError('forming_or_future_candle')
    if frames is None:frames=build_features(candles,Config(step_seconds=period),AgentConfig())
    f=frames[-1];last=candles[-1]
    o,h,l,c=map(float,(last.open,last.high,last.low,last.close));width=h-l
    body=abs(c-o)/width if width else 0.;upper=(h-max(o,c))/width if width else 0.;lower=(min(o,c)-l)/width if width else 0.
    patterns=[];pa='ABSTAIN'
    if len(candles)>1:
        prev=candles[-2];po,pc=map(float,(prev.open,prev.close))
        if c>o and pc<po and o<=pc and c>=po:patterns.append('bullish_engulfing');pa='UP'
        elif c<o and pc>po and o>=pc and c<=po:patterns.append('bearish_engulfing');pa='DOWN'
    if lower>=.55 and c>=o and body>=.1:patterns.append('lower_wick_rejection');pa='UP'
    elif upper>=.55 and c<=o and body>=.1:patterns.append('upper_wick_rejection');pa='DOWN'
    prior=candles[-21:-1]
    resistance=max((float(x.high) for x in prior),default=h);support=min((float(x.low) for x in prior),default=l)
    if c>resistance and c>o and body>=.35:patterns.append('resistance_breakout');pa='UP'
    elif c<support and c<o and body>=.35:patterns.append('support_breakdown');pa='DOWN'
    if body<.15:patterns.append('indecisive_body');pa='ABSTAIN'
    if not patterns:patterns=['no_confirmed_pattern']
    atr=f.get('atr');ema_fast,ema_slow=f.get('ema_fast'),f.get('ema_slow')
    trend='ABSTAIN' if ema_fast is None or ema_slow is None or ema_fast==ema_slow else 'UP' if ema_fast>ema_slow else 'DOWN'
    close=[float(x.close) for x in candles];change=(close[-1]-close[-4])/atr if atr and len(close)>=4 else None
    acceleration=(frames[-1].get('macd_histogram')-frames[-2].get('macd_histogram')) if len(frames)>1 and all(x.get('macd_histogram') is not None for x in frames[-2:]) else None
    momentum='ABSTAIN' if change is None or abs(change)<.15 else 'UP' if change>0 else 'DOWN'
    separation=abs(ema_fast-ema_slow)/atr if atr and ema_fast is not None and ema_slow is not None else None
    efficiency=f.get('efficiency');regime='TREND' if efficiency is not None and efficiency>=.2 and separation is not None and separation>=.2 else 'RANGE_OR_UNCLEAR'
    model_results={}
    for duration in (60,300):
        if not include_models:continue
        if period!=60:model_results[str(duration)]={'vote':'ABSTAIN','reasons':['ml_requires_1m_source'],'training':None};continue
        model=_model(candles,frames,duration//60)
        if not model:model_results[str(duration)]={'vote':'ABSTAIN','reasons':['training_unavailable'],'training':None};continue
        prediction=model.evaluate(f).json();validation=[]
        for i in range(model.training['fit_end_exclusive']+5,len(candles)-2-duration//60+1):
            vote=model.evaluate(frames[i]).vote
            if vote not in ('UP','DOWN'):continue
            delta=candles[i+2+duration//60-1].close-candles[i+2].open
            if delta:validation.append((delta>0)==(vote=='UP'))
        model_results[str(duration)]={'vote':prediction['vote'],'reasons':prediction['reasons'],'training':model.snapshot(),
            'validation':{'kind':'chronological_prefix_holdout','decisive_examples':len(validation),'correct_direction':sum(validation),'calibrated':False,'edge_demonstrated':False}}
    return {'version':'candle-intelligence-2','basis':'completed_observed_ohlc_only','available_at':(last.timestamp+timedelta(seconds=period)).isoformat(),
            'recent_bar':{'vote':'UP' if c>o else 'DOWN' if c<o else 'ABSTAIN','body_fraction':body,'body_atr':abs(c-o)/atr if atr else None},
            'pattern':{'vote':pa,'reasons':patterns,'body_fraction':body,'upper_wick_fraction':upper,'lower_wick_fraction':lower,'support':support,'resistance':resistance},
            'trend':{'vote':trend,'ema_fast':ema_fast,'ema_slow':ema_slow,'separation_atr':separation,'atr':atr},
            'momentum':{'vote':momentum,'change_3_bars_atr':change,'macd_acceleration':acceleration},
            'regime':{'state':regime,'efficiency':efficiency},'models':model_results,
            'feature_rows':len(frames),'not_a_winning_probability':True,'future_candle_known':False}


def research_decision(snapshot,selected_vote,duration,use_ml=False):
    research=snapshot.get('intelligence') or {};evidence={};reasons=[]
    if not research:return 'ABSTAIN',['research_warmup'],{}
    if selected_vote not in ('UP','DOWN'):return 'ABSTAIN',['research_indicators_not_aligned'],{}
    directional={k:research.get(k,{}).get('vote','ABSTAIN') for k in ('pattern','trend','momentum')}
    agreeing=sum(v==selected_vote for v in directional.values());opposing=sum(v in ('UP','DOWN') and v!=selected_vote for v in directional.values())
    evidence.update(directional,agreeing_factors=agreeing,opposing_factors=opposing,regime=research.get('regime',{}).get('state'))
    recent=research.get('recent_bar') or {};evidence['recent_bar']=recent
    if recent.get('vote')!=selected_vote or recent.get('body_fraction',0)<.15:reasons.append('research_recent_candle_not_confirmed')
    # Require independent candle/momentum support beyond an indicator alignment.
    if directional['trend']!=selected_vote:reasons.append('research_trend_conflict')
    if agreeing<2 or opposing:reasons.append('research_candle_momentum_not_confirmed')
    if use_ml:
        model=research.get('models',{}).get(str(duration),{});evidence['ml_vote']=model.get('vote','ABSTAIN')
        if model.get('vote')!=selected_vote:reasons.append('research_ml_not_aligned')
    return ('ABSTAIN' if reasons else selected_vote),reasons or ['research_evidence_aligned'],evidence


def range_context_guard(snapshot, vote):
    """Use range context only when a directional barrier and contrary momentum agree."""
    intelligence=snapshot.get('intelligence') or {}
    if (intelligence.get('regime') or {}).get('state')!='RANGE_OR_UNCLEAR' or vote not in ('UP','DOWN'):
        return None
    trend=intelligence.get('trend') or {}
    pattern=intelligence.get('pattern') or {}
    momentum=intelligence.get('momentum') or {}
    chart=snapshot.get('chart') or []
    try:
        close=float(chart[-1]['close']);atr=float(trend['atr'])
        barrier=float(pattern['resistance' if vote=='UP' else 'support'])
        distance=(barrier-close if vote=='UP' else close-barrier)/atr
    except (KeyError,TypeError,ValueError,IndexError,ZeroDivisionError):
        return None
    opposite='DOWN' if vote=='UP' else 'UP'
    if all(isfinite(v) for v in (close,atr,barrier,distance)) and atr>0 and 0<=distance<=0.5 and momentum.get('vote')==opposite:
        return 'alert_range_barrier_counter_momentum'
    return None


def five_minute_context(snapshot):
    """Report the latest fully closed five-minute candle derived from 1M OHLC."""
    rows=snapshot.get('chart') or []
    if (snapshot.get('assumptions') or {}).get('step_seconds')!=60:
        return {'state':'unavailable','reason':'requires_1m_candles'}
    try:
        stamp=datetime.fromisoformat(snapshot['available_at'])
        if stamp.utcoffset()!=timedelta(0):raise ValueError()
        end=int(stamp.timestamp())//300*300
        wanted=[end-300+i*60 for i in range(5)]
        indexed={}
        for row in rows:
            t=datetime.fromisoformat(row['time'])
            if t.utcoffset()!=timedelta(0):raise ValueError()
            key=int(t.timestamp())
            if key in indexed:raise ValueError()
            indexed[key]=row
        if any(t not in indexed for t in wanted):return {'state':'unavailable','reason':'missing_closed_candles'}
        first,last=indexed[wanted[0]],indexed[wanted[-1]]
        opening=float(first['open']);closing=float(last['close'])
        if not isfinite(opening) or not isfinite(closing) or opening<=0 or closing<=0:raise ValueError()
        return {'state':'observed','vote':'UP' if closing>opening else 'DOWN' if closing<opening else 'ABSTAIN',
                'start':datetime.fromtimestamp(end-300,timezone.utc).isoformat(),
                'end':datetime.fromtimestamp(end,timezone.utc).isoformat(),
                'basis':'five_completed_1m_candles','calibrated_probability':False}
    except (KeyError,TypeError,ValueError,OverflowError):
        return {'state':'unavailable','reason':'invalid_candles'}
