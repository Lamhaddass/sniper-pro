"""User-confirmed alert policy. Independent of the preserved V0.3 baseline."""
from copy import deepcopy
from hashlib import sha256
import json,math
import re
from datetime import datetime,timedelta
from .market_intelligence import research_decision,range_context_guard,five_minute_context

DEFAULT_POLICY={'duration_seconds':60,'indicators':['EMA','RSI','MACD'],'price_action_filter':False,'regime_filter':False}


def validate_policy(value):
    if not isinstance(value,dict) or not set(DEFAULT_POLICY)<=set(value) or set(value)-set(DEFAULT_POLICY)-{'watchlist','analysis_mode','ml_enabled','entry_policy'}:raise ValueError('alert_invalid_policy')
    if type(value['duration_seconds']) is not int or value['duration_seconds'] not in (60,300):raise ValueError('alert_invalid_duration')
    selected=value['indicators']
    if not isinstance(selected,list) or not 1<=len(selected)<=3 or any(type(x) is not str or x not in ('EMA','RSI','MACD') for x in selected) or len(set(selected))!=len(selected):raise ValueError('alert_indicators_required')
    if any(type(value[k]) is not bool for k in ('price_action_filter','regime_filter')):raise ValueError('alert_invalid_policy')
    if 'watchlist' in value and value['watchlist']!=['*'] and (not isinstance(value['watchlist'],list) or not 1<=len(value['watchlist'])<=500 or any(not isinstance(x,str) or not re.fullmatch(r'[A-Z]{3}/[A-Z]{3}(?: \(OTC\))?',x) for x in value['watchlist']) or len(set(value['watchlist']))!=len(value['watchlist'])):raise ValueError('alert_invalid_watchlist')
    if value.get('analysis_mode','indicators') not in ('indicators','research') or value.get('entry_policy','bar_open') not in ('bar_open','next_minute') or type(value.get('ml_enabled',False)) is not bool:raise ValueError('alert_invalid_policy')
    if value.get('ml_enabled') and value.get('analysis_mode')!='research':raise ValueError('alert_ml_requires_research')
    return dict(value,indicators=[x for x in ('EMA','RSI','MACD') if x in selected])


def policy_id(config):return sha256(json.dumps(validate_policy(config),sort_keys=True,separators=(',',':')).encode()).hexdigest()


def evaluate(snapshot,config):
    """All selected directional indicators must agree. ATR/risk remain mandatory.

    Expiry is independent of the source chart period, not a relabelled candle.
    No base result is mutated; both decisions and selected evidence are retained.
    """
    config=validate_policy(config);result=deepcopy(snapshot)
    agents={a['agent']:a for a in snapshot.get('agents',[]) if isinstance(a,dict) and 'agent' in a}
    evidence=agents.get('technical',{}).get('evidence',{})
    def number(key):
        v=evidence.get(key)
        return float(v) if type(v) in (int,float) and math.isfinite(v) else None
    fast,slow,rsi,hist=[number(k) for k in ('ema_fast','ema_slow','rsi','macd_histogram')]
    def side(value):return 'UP' if value>0 else 'DOWN' if value<0 else 'ABSTAIN'
    votes={'EMA':'ABSTAIN' if fast is None or slow is None else side(fast-slow),
           'RSI':'UP' if rsi is not None and 50<rsi<=70 else 'DOWN' if rsi is not None and 30<=rsi<50 else 'ABSTAIN',
           'MACD':'ABSTAIN' if hist is None else side(hist)}
    selected={k:votes[k] for k in config['indicators']};risk=agents.get('risk_gate',{}).get('vote')
    reasons=[];directional=[v for v in selected.values() if v in ('UP','DOWN')]
    if {'EMA','MACD'}<=set(selected) and selected['EMA']==selected['MACD'] and selected['EMA'] in ('UP','DOWN'):
        vote=selected['EMA']
        if 'RSI' in selected and ((vote=='UP' and rsi is not None and rsi>=75) or
                                  (vote=='DOWN' and rsi is not None and rsi<=25)):
            reasons.append('alert_rsi_extreme_against_entry')
    elif directional:
        up=directional.count('UP');down=directional.count('DOWN')
        vote='UP' if up>down else 'DOWN' if down>up else 'ABSTAIN'
    else:vote='ABSTAIN'
    if risk!='ALLOW':reasons.append('alert_risk_blocked')
    range_reason=range_context_guard(snapshot,vote)
    if range_reason:reasons.append(range_reason)
    required=1 if len(selected)==1 else 2
    if vote=='ABSTAIN' or directional.count(vote)<required:reasons.append('alert_indicators_disagree')
    intelligence=snapshot.get('intelligence') or {}
    candle=intelligence.get('recent_bar') or {}
    momentum=intelligence.get('momentum') or {}
    pattern=intelligence.get('pattern') or {}
    if vote in ('UP','DOWN') and intelligence:
        opposing='DOWN' if vote=='UP' else 'UP'
        if candle.get('vote')==opposing and (candle.get('body_fraction') or 0)>=0.5 and momentum.get('vote')==opposing:
            reasons.append('alert_candle_momentum_conflict')
        if pattern.get('vote')==opposing and momentum.get('vote')==opposing:
            reasons.append('alert_pattern_momentum_conflict')
    price_vote=agents.get('price_action',{}).get('vote')
    if config['price_action_filter'] and price_vote in ('UP','DOWN') and price_vote!=vote:reasons.append('alert_price_action_not_aligned')
    if config['regime_filter'] and agents.get('market_regime',{}).get('vote')!='ALLOW':reasons.append('alert_regime_blocked')
    research_evidence={}
    if config.get('watchlist') and config['watchlist']!=['*'] and snapshot.get('asset') not in config['watchlist']:reasons.append('alert_pair_not_selected')
    if config.get('analysis_mode')=='research':
        research_vote,research_reasons,research_evidence=research_decision(snapshot,vote,config['duration_seconds'],config.get('ml_enabled',False))
        if research_vote=='ABSTAIN':reasons.extend(research_reasons)
    decision={'agent':'decision','vote':'ABSTAIN' if reasons else vote,'score':0,'reasons':reasons or ['research_evidence_aligned' if config.get('analysis_mode')=='research' else 'alert_balanced_indicators_aligned'],
              'score_semantics':'no calibrated winning probability','evidence':{'selected_indicator_votes':selected,'risk_gate':risk,
                  'price_action_filter':config['price_action_filter'],'regime_filter':config['regime_filter'],'research':research_evidence,
                  'candle':deepcopy(candle),'momentum':deepcopy(momentum),'pattern':deepcopy(pattern),
                  'market_regime':deepcopy(intelligence.get('regime') or {}),'five_minute_context':five_minute_context(snapshot)}}
    result['baseline_decision']=deepcopy(snapshot.get('decision'));result['decision']=decision
    result['alert_policy']=dict(config,policy_id=policy_id(config),version='1.2-balanced-fast',analysis_period_seconds=snapshot.get('assumptions',{}).get('step_seconds'))
    if config.get('entry_policy')=='next_minute':result['planned_entry_at']=(datetime.fromisoformat(snapshot['available_at'])+timedelta(seconds=60)).isoformat()
    result['signal_id']=sha256((str(snapshot.get('signal_id'))+result['alert_policy']['policy_id']+json.dumps(decision,sort_keys=True)).encode()).hexdigest()
    return result
